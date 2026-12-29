#!/usr/bin/env python3
"""Verify a built p1 boot-manager FIT against the pinned stock device FIT.

This module is deliberately strict: any malformed FDT/FIT, unexpected node
layout, hash mismatch, shadow-node difference, sidecar mismatch or (for the
locked-wrapper test variant) unexpected initramfs entry raises ValueError.
It only reads local files.
"""
import hashlib
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STOCK_FIT = Path("/tmp/inklab-fit/fit-stock-dev.itb")
STOCK_FIT_SHA256 = (
    "e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb")
STOCK_FIT_SIZE = 10658807
STOCK_KERNEL_SHA256 = (
    "71260c63882d8da79cd44afcebaafe654b675a017768c4a6d386b897cc2dc433")
STOCK_KERNEL_SIZE = 7801896
STOCK_RAMDISK_SHA256 = (
    "e483de780be3b6d15fa01500e3a47ab2954edb547108563a1601eec9db196a35")
STOCK_RAMDISK_SIZE = 2778624
STOCK_HASHED_NODES_SHA256 = (
    "612722dae41924db469affdbe11ea750b352202b2f01152e66e8d1bc049f59c2")
NEW_HASHED_NODES_SHA256 = (
    "b72ff2b0b0be177e9c9d52c6155f158956e2e23e44d497a6def959fba83a1c57")
STOCK_HASHED_STRINGS = (0, 219)
ZIMAGE_MAGIC = bytes.fromhex("18286f01")
ZIMAGE_MAGIC_SHA256 = (
    "9fc5bf3c8a6d33c54db99edfdcc9eef6e8d0b43e7bc6ca5058d481a48972db37")
P1_BYTES = 13631488

FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9

HEADER_FIELDS = (
    "magic", "totalsize", "off_dt_struct", "off_dt_strings", "off_mem_rsvmap",
    "version", "last_comp_version", "boot_cpuid_phys", "size_dt_strings",
    "size_dt_struct",
)

MAGIC_NODE_MAP = {
    b"/images/kernel": b"/images/orig/kernel",
    b"/images/kernel/hash": b"/images/orig/kernel/hash",
    b"/images/ramdisk": b"/images/orig/ramdisk",
    b"/images/ramdisk/hash": b"/images/orig/ramdisk/hash",
}

# Locked-wrapper initramfs entry pins. mtime/ino are intentionally not pinned.
LOCKED_DIRS = (
    "bin", "dev", "etc", "lib", "mnt", "proc", "sbin", "sys", "tmp", "usr",
    "usr/sbin", "usr/lib",
)
LOCKED_NODES = (
    ("dev/console", 0o020600, 5, 1),
    ("dev/null", 0o020666, 1, 3),
)
LOCKED_WRAPPER_INIT = (
    b"#!/bin/busybox sh\n"
    b"if [ ! -e /dev/ttyS0 ]; then\n"
    b"    mknod /dev/ttyS0 c 4 64 || exit 1\n"
    b"fi\n"
    b"exec /real-init >/dev/ttyS0 2>&1\n"
)
LOCKED_FILES = (
    ("init", 0o100755, 121,
     "d324ffd365f8632171b2957cb9b07af0d6258c8c8f442ed0fa64ae7f3d061b21"),
    ("real-init", 0o100755, 18950,
     "7e4547491c6ee9fbb14fd347b58179fe0c468ae0ba99ce2bc4b2dfd9becfa4b3"),
    ("bin/busybox", 0o100755, 1284688,
     "9b89dbebc390b4b9174a449df18b422892387bf35717a63cf1e0aef5b4e8dcfe"),
    ("usr/sbin/kexec", 0o100755, 91772,
     "aeaf3d4a99831ff56f3af685095e6d293fd0f7e3f5264cef34ba9246aec57e71"),
    ("lib/ld-musl-armhf.so.1", 0o100755, 538332,
     "30ad527c462b535e1b83932f70f1b6f3b00d999f95683fc1c3a877d0ac8e779e"),
    ("usr/lib/liblzma.so.5", 0o100755, 156896,
     "baba3625e55da21be7f2d654de34b94f6ee35374790f804339ab2a7a412e3c0a"),
    ("usr/lib/libz.so.1", 0o100755, 66892,
     "da5dd062f7bb2334452e6da0fffccdd691a4a478a502c4bdadbb3c29bca0bca1"),
    ("usr/lib/libzstd.so.1", 0o100755, 464144,
     "064a6aacc93e846882fd46772b89e6e659c16dfe03d0a2928de53f7f1e69c019"),
    ("etc/bootmgr.conf", 0o100644, 460,
     "6afeb87f8be88742c5fe5328cb5c61de6f15332503a95b8362cf22907b510f46"),
)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _parse_header(data):
    if len(data) < 40:
        raise ValueError("FDT too short for header")
    vals = struct.unpack(">10I", data[:40])
    h = dict(zip(HEADER_FIELDS, vals))
    if h["magic"] != 0xD00DFEED:
        raise ValueError(f"bad FDT magic {h['magic']:#x}")
    if h["totalsize"] != len(data):
        raise ValueError(
            f"FDT totalsize {h['totalsize']} != file size {len(data)}")
    if h["totalsize"] < 40:
        raise ValueError("FDT totalsize too small")
    if h["off_mem_rsvmap"] < 40:
        raise ValueError("bad off_mem_rsvmap")
    if h["off_dt_struct"] + h["size_dt_struct"] > h["off_dt_strings"]:
        raise ValueError("struct overlaps strings")
    if h["off_dt_strings"] + h["size_dt_strings"] > h["totalsize"]:
        raise ValueError("strings extend past totalsize")
    if h["off_dt_struct"] % 4 or h["off_dt_strings"] % 4:
        raise ValueError("unaligned FDT blocks")
    return h


def _parse_struct(data, h):
    base = h["off_dt_struct"]
    strings = h["off_dt_strings"]
    size = h["size_dt_struct"]
    s_end = strings + h["size_dt_strings"]
    pos = 0
    stack = []
    nodes = []
    cur = None
    ended = False
    while pos < size:
        if base + pos + 4 > base + size:
            raise ValueError("truncated FDT tag")
        tag = struct.unpack(">I", data[base + pos:base + pos + 4])[0]
        if tag == FDT_BEGIN_NODE:
            if ended:
                raise ValueError("node after FDT_END")
            nul = data.find(b"\0", base + pos + 4, base + size)
            if nul < 0:
                raise ValueError("unterminated node name")
            raw = data[base + pos + 4:nul]
            try:
                name = raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(f"bad node name: {error}") from None
            padded = (len(raw) + 1 + 3) & ~3
            if pos + 4 + padded > size:
                raise ValueError("node name padding overruns struct")
            pad = data[nul + 1:base + pos + 4 + padded]
            if pad != b"\0" * len(pad):
                raise ValueError("non-zero node name padding")
            parent_path = stack[-1]["path"] if stack else ""
            if parent_path == "":
                if name != "" or nodes:
                    raise ValueError("bad root node")
                path = "/"
            elif parent_path == "/":
                path = "/" + name
            else:
                path = parent_path + "/" + name
            if not name and parent_path != "":
                raise ValueError("empty child node name")
            node = {"path": path, "name": name, "begin": pos, "props": [],
                    "children": [], "parent": stack[-1] if stack else None}
            if stack:
                stack[-1]["children"].append(node)
            stack.append(node)
            nodes.append(node)
            cur = node
            pos += 4 + padded
        elif tag == FDT_END_NODE:
            if ended or not stack:
                raise ValueError("unbalanced FDT_END_NODE")
            node = stack.pop()
            node["end"] = pos + 4
            cur = stack[-1] if stack else None
            pos += 4
        elif tag == FDT_PROP:
            if ended or cur is None:
                raise ValueError("property outside node")
            if pos + 12 > size:
                raise ValueError("truncated FDT property")
            ln, noff = struct.unpack(
                ">II", data[base + pos + 4:base + pos + 12])
            if noff >= h["size_dt_strings"]:
                raise ValueError("property name offset out of range")
            nstart = strings + noff
            nend = data.find(b"\0", nstart, s_end)
            if nend < 0:
                raise ValueError("unterminated property name")
            try:
                nm = data[nstart:nend].decode("ascii")
            except UnicodeDecodeError:
                raise ValueError("non-ascii property name") from None
            padded = (ln + 3) & ~3
            prop_end = pos + 12 + padded
            if base + prop_end > base + size:
                raise ValueError("property data overruns struct")
            dstart = base + pos + 12
            pad = data[dstart + ln:dstart + padded]
            if pad != b"\0" * len(pad):
                raise ValueError(f"non-zero property padding: {cur['path']} {nm}")
            if any(p["name"] == nm for p in cur["props"]):
                raise ValueError(f"duplicate property {nm} in {cur['path']}")
            prop = {"name": nm, "pos": pos, "len": ln, "nameoff": noff,
                    "data_pos": pos + 12, "end": prop_end}
            cur["props"].append(prop)
            pos = prop_end
        elif tag == FDT_NOP:
            if ended:
                raise ValueError("NOP after FDT_END")
            pos += 4
        elif tag == FDT_END:
            if ended:
                raise ValueError("duplicate FDT_END")
            ended = True
            pos += 4
            if stack:
                raise ValueError("unclosed node at FDT_END")
            if pos != size:
                raise ValueError("trailing struct bytes after FDT_END")
            return nodes
        else:
            raise ValueError(f"bad FDT tag {tag:#x} at struct offset {pos}")
    if not ended:
        raise ValueError("missing FDT_END")
    return nodes


def _by_path(nodes, path):
    found = [n for n in nodes if n["path"] == path]
    if len(found) != 1:
        raise ValueError(f"expected one node {path}, found {len(found)}")
    return found[0]


def _prop(node, name):
    found = [p for p in node["props"] if p["name"] == name]
    if len(found) != 1:
        raise ValueError(
            f"expected one property {node['path']}:{name}, found {len(found)}")
    return found[0]


def _prop_raw(data, h, p):
    base = h["off_dt_struct"]
    return data[base + p["pos"]:base + p["end"]]


def _prop_value(data, h, p):
    base = h["off_dt_struct"]
    return data[base + p["data_pos"]:base + p["data_pos"] + p["len"]]


def _node_bytes(data, h, node):
    base = h["off_dt_struct"]
    return data[base + node["begin"]:base + node["end"]]


def _strip_prop(node_bytes, node, p):
    a = p["pos"] - node["begin"]
    b = p["end"] - node["begin"]
    return node_bytes[:a] + node_bytes[b:]


def _load_stock(stock_path):
    path = Path(stock_path) if stock_path is not None else DEFAULT_STOCK_FIT
    if not path.is_file():
        raise ValueError(f"stock FIT missing: {path}")
    data = path.read_bytes()
    if _sha256(data) != STOCK_FIT_SHA256 or len(data) != STOCK_FIT_SIZE:
        raise ValueError(f"stock FIT checksum/size mismatch: {path}")
    h = _parse_header(data)
    expected = {
        "totalsize": STOCK_FIT_SIZE,
        "off_dt_struct": 56,
        "off_dt_strings": 10658576,
        "off_mem_rsvmap": 40,
        "version": 17,
        "last_comp_version": 16,
        "boot_cpuid_phys": 0,
        "size_dt_strings": 219,
        "size_dt_struct": 10658520,
    }
    for key, value in expected.items():
        if h[key] != value:
            raise ValueError(f"stock FIT header {key}={h[key]} != {value}")
    if data[40:56] != b"\0" * 16:
        raise ValueError("unexpected stock mem_rsvmap")
    nodes = _parse_struct(data, h)
    images = _by_path(nodes, "/images")
    if [c["name"] for c in images["children"]] != [
            "kernel", "ramdisk", "fdt-mt8113-ao5"]:
        raise ValueError("unexpected stock /images layout")
    kern = _by_path(nodes, "/images/kernel")
    rd = _by_path(nodes, "/images/ramdisk")
    fdt_node = _by_path(nodes, "/images/fdt-mt8113-ao5")
    conf = _by_path(nodes, "/configurations/conf-mt8113-ao5")
    sig = _by_path(nodes, "/configurations/conf-mt8113-ao5/signature")
    for node, hnode in (
            (kern, _by_path(nodes, "/images/kernel/hash")),
            (rd, _by_path(nodes, "/images/ramdisk/hash"))):
        payload = _prop_value(data, h, _prop(node, "data"))
        hv = _prop_value(data, h, _prop(hnode, "value"))
        if hv != hashlib.sha256(payload).digest():
            raise ValueError(f"stock FIT hash mismatch in {node['path']}")
    kdata = _prop_value(data, h, _prop(kern, "data"))
    rdata = _prop_value(data, h, _prop(rd, "data"))
    if len(kdata) != STOCK_KERNEL_SIZE or _sha256(kdata) != STOCK_KERNEL_SHA256:
        raise ValueError("stock kernel payload pin mismatch")
    if len(rdata) != STOCK_RAMDISK_SIZE or _sha256(rdata) != STOCK_RAMDISK_SHA256:
        raise ValueError("stock ramdisk payload pin mismatch")
    if _prop_value(data, h, _prop(fdt_node, "data"))[:4] != bytes.fromhex("d00dfeed"):
        raise ValueError("stock FDT payload bad magic")
    hn_val = _prop_value(data, h, _prop(sig, "hashed-nodes"))
    if _sha256(hn_val) != STOCK_HASHED_NODES_SHA256:
        raise ValueError("stock hashed-nodes pin mismatch")
    if struct.unpack(">II", _prop_value(
            data, h, _prop(sig, "hashed-strings"))) != STOCK_HASHED_STRINGS:
        raise ValueError("stock hashed-strings pin mismatch")
    if [p["name"] for p in conf["props"]] != [
            "description", "anti-rollback-version", "kernel", "ramdisk", "fdt"]:
        raise ValueError("unexpected stock config properties")
    return {
        "path": path, "data": data, "h": h, "nodes": nodes,
        "images": images, "kern": kern, "rd": rd, "fdt": fdt_node,
        "conf": conf, "sig": sig,
    }


def _expected_new_hashed_nodes(stock):
    data, h, sig = stock["data"], stock["h"], stock["sig"]
    hn_val = _prop_value(data, h, _prop(sig, "hashed-nodes"))
    if not hn_val.endswith(b"\0"):
        raise ValueError("stock hashed-nodes not NUL terminated")
    entries = hn_val[:-1].split(b"\0")
    if any(not e for e in entries):
        raise ValueError("empty stock hashed-nodes entry")
    mapped = [MAGIC_NODE_MAP.get(e, e) for e in entries]
    out = b"".join(e + b"\0" for e in mapped)
    if len(out) != 177 or _sha256(out) != NEW_HASHED_NODES_SHA256:
        raise ValueError("derived hashed-nodes pin mismatch")
    return out


def _decode_gzip_strict(data):
    if data[:2] != b"\x1f\x8b":
        raise ValueError("locked wrapper ramdisk is not gzip")
    obj = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = obj.decompress(data)
        out += obj.flush()
    except zlib.error as error:
        raise ValueError(f"gzip error: {error}") from None
    if not obj.eof:
        raise ValueError("truncated gzip stream")
    if obj.unused_data or obj.unconsumed_tail:
        raise ValueError("trailing bytes after gzip stream")
    return out


def _parse_newc(raw):
    pos = 0
    records = []
    names = set()
    trailer_seen = False
    while True:
        if pos + 110 > len(raw):
            raise ValueError("truncated newc header")
        hdr = raw[pos:pos + 110]
        if hdr[:6] != b"070701":
            raise ValueError(f"bad newc magic at {pos}: {hdr[:6]!r}")
        fields = []
        for i in range(13):
            token = hdr[6 + 8 * i:6 + 8 * (i + 1)]
            try:
                fields.append(int(token, 16))
            except ValueError:
                raise ValueError(f"bad newc hex field at {pos}") from None
        (ino, mode, uid, gid, nlink, mtime, fsize, devmaj, devmin,
         rdevmaj, rdevmin, namesize, check) = fields
        if namesize < 1:
            raise ValueError("newc namesize < 1")
        name_start = pos + 110
        name_end = name_start + namesize
        if name_end > len(raw):
            raise ValueError("newc name overruns archive")
        name_raw = raw[name_start:name_end]
        if name_raw[-1] != 0:
            raise ValueError("newc name not NUL terminated")
        if b"\0" in name_raw[:-1]:
            raise ValueError("embedded NUL in newc name")
        try:
            name = name_raw[:-1].decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("non-ascii newc name") from None
        if name != "TRAILER!!!":
            if not name or name.startswith("/") or ".." in name.split("/"):
                raise ValueError(f"invalid newc entry name {name!r}")
            if name in names:
                raise ValueError(f"duplicate newc entry {name!r}")
            names.add(name)
        data_start = (name_end + 3) & ~3
        if data_start > len(raw):
            raise ValueError("newc name padding overruns archive")
        if raw[name_end:data_start] != b"\0" * (data_start - name_end):
            raise ValueError("non-zero newc name padding")
        data_end = data_start + fsize
        if data_end > len(raw):
            raise ValueError("newc data overruns archive")
        next_pos = (data_end + 3) & ~3
        if next_pos > len(raw):
            raise ValueError("newc data padding overruns archive")
        if raw[data_end:next_pos] != b"\0" * (next_pos - data_end):
            raise ValueError("non-zero newc data padding")
        records.append({
            "name": name, "ino": ino, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "mtime": mtime, "size": fsize, "devmaj": devmaj,
            "devmin": devmin, "rdevmaj": rdevmaj, "rdevmin": rdevmin,
            "check": check, "data": raw[data_start:data_end],
        })
        pos = next_pos
        if name == "TRAILER!!!":
            trailer_seen = True
            break
    if not trailer_seen:
        raise ValueError("newc archive missing TRAILER!!!")
    if any(b != 0 for b in raw[pos:]):
        raise ValueError("non-zero bytes after newc trailer")
    return records


def _verify_locked_wrapper(ramdisk):
    raw = _decode_gzip_strict(ramdisk)
    records = _parse_newc(raw)
    expected = []
    for name in LOCKED_DIRS:
        expected.append((name, 0o040755, 0, 0, 0, 2, 0, None, None))
    for name, mode, rmaj, rmin in LOCKED_NODES:
        expected.append((name, mode, 0, 0, 0, 1, 0, (rmaj, rmin), None))
    for name, mode, size, sha in LOCKED_FILES:
        expected.append((name, mode, 0, 0, 0, 1, size, None, sha))
    expected.append(("TRAILER!!!", 0, None, None, None, None, 0, None, None))
    trailer = records[-1]
    body = records[:-1]
    if trailer["name"] != "TRAILER!!!":
        raise ValueError("missing newc trailer")
    if (trailer["mode"] != 0 or trailer["size"] != 0 or trailer["nlink"] != 1
            or trailer["ino"] != 0 or trailer["check"] != 0):
        raise ValueError("unexpected newc trailer fields")
    if len(body) != len(expected) - 1:
        raise ValueError(
            f"locked wrapper has {len(body)} entries, expected {len(expected) - 1}")
    for rec, exp in zip(body, expected):
        (name, mode, uid, gid, rdev, nlink, size, node, sha) = exp
        if rec["name"] != name:
            raise ValueError(
                f"locked wrapper entry order mismatch: {rec['name']!r} != {name!r}")
        if rec["mode"] != mode:
            raise ValueError(f"locked wrapper mode mismatch: {name}")
        if rec["uid"] != uid or rec["gid"] != gid:
            raise ValueError(f"locked wrapper owner mismatch: {name}")
        if (rec["devmaj"], rec["devmin"]) != (3, 1) or rec["check"] != 0:
            raise ValueError(f"locked wrapper device/check mismatch: {name}")
        if rec["nlink"] != nlink:
            raise ValueError(f"locked wrapper nlink mismatch: {name}")
        if rec["size"] != size:
            raise ValueError(f"locked wrapper size mismatch: {name}")
        if node is not None:
            if (rec["rdevmaj"], rec["rdevmin"]) != node:
                raise ValueError(f"locked wrapper rdev mismatch: {name}")
        elif (rec["rdevmaj"], rec["rdevmin"]) != (0, 0):
            raise ValueError(f"locked wrapper unexpected rdev: {name}")
        if sha is not None:
            if _sha256(rec["data"]) != sha:
                raise ValueError(f"locked wrapper content hash mismatch: {name}")
            if name == "init" and rec["data"] != LOCKED_WRAPPER_INIT:
                raise ValueError("locked wrapper /init text mismatch")
        elif rec["size"] != 0:
            raise ValueError(f"locked wrapper non-file has data: {name}")


def _verify_props_equal(data, h, node, stock_data, stock_h, stock_node,
                        skip=()):
    if [p["name"] for p in node["props"]] != [
            p["name"] for p in stock_node["props"]]:
        raise ValueError(f"property order mismatch in {node['path']}")
    for p, sp in zip(node["props"], stock_node["props"]):
        if p["name"] in skip:
            continue
        if _prop_raw(data, h, p) != _prop_raw(stock_data, stock_h, sp):
            raise ValueError(f"property mismatch: {node['path']}:{p['name']}")
        if p["nameoff"] != sp["nameoff"]:
            raise ValueError(
                f"property nameoff mismatch: {node['path']}:{p['name']}")


def _verify_image_node(data, h, node, hnode, stock, stock_node, stock_hnode,
                       expected_sha256):
    payload = _prop_value(data, h, _prop(node, "data"))
    if not payload:
        raise ValueError(f"empty payload in {node['path']}")
    digest = _sha256(payload)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError(
            f"payload checksum mismatch in {node['path']}: "
            f"{digest} != {expected_sha256}")
    sd = stock["data"]
    sh = stock["h"]
    if [p["name"] for p in node["props"]] != [
            p["name"] for p in stock_node["props"]]:
        raise ValueError(f"property order mismatch in {node['path']}")
    for p, sp in zip(node["props"], stock_node["props"]):
        if p["name"] == "data":
            if p["nameoff"] != sp["nameoff"] or p["len"] != len(payload):
                raise ValueError(f"data prop header mismatch in {node['path']}")
            continue
        if _prop_raw(data, h, p) != _prop_raw(sd, sh, sp):
            raise ValueError(
                f"property mismatch: {node['path']}:{p['name']}")
    if [p["name"] for p in hnode["props"]] != [
            p["name"] for p in stock_hnode["props"]]:
        raise ValueError(f"hash property order mismatch in {hnode['path']}")
    for p, sp in zip(hnode["props"], stock_hnode["props"]):
        if p["name"] == "value":
            if p["nameoff"] != sp["nameoff"] or p["len"] != 32:
                raise ValueError(f"hash value prop header mismatch: {hnode['path']}")
            hv = _prop_value(data, h, p)
            if hv != hashlib.sha256(payload).digest():
                raise ValueError(f"hash value mismatch: {hnode['path']}")
            if hv.hex() != digest:
                raise ValueError(f"hash digest mismatch: {hnode['path']}")
        elif _prop_raw(data, h, p) != _prop_raw(sd, sh, sp):
            raise ValueError(
                f"hash property mismatch: {hnode['path']}:{p['name']}")
    return payload, digest


def verify_fit(path, *, stock_fit=None, expected_kernel_sha256=None,
               expected_ramdisk_sha256=None, locked_wrapper=False):
    """Strictly verify a boot-manager FIT; return summary dict or raise ValueError."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"FIT missing: {path}")
    data = path.read_bytes()
    if len(data) > P1_BYTES:
        raise ValueError(f"FIT {len(data)} exceeds p1 region {P1_BYTES}")
    stock = _load_stock(stock_fit)
    sd, sh = stock["data"], stock["h"]
    h = _parse_header(data)
    nodes = _parse_struct(data, h)

    # Header: only offsets/sizes move; everything else matches stock.
    for key in ("magic", "off_mem_rsvmap", "version", "last_comp_version",
                "boot_cpuid_phys", "size_dt_strings"):
        if h[key] != sh[key]:
            raise ValueError(f"header {key} mismatch: {h[key]} != {sh[key]}")
    if h["off_dt_struct"] != sh["off_dt_struct"]:
        raise ValueError("off_dt_struct changed")
    if h["off_dt_strings"] - sh["off_dt_strings"] != (
            h["size_dt_struct"] - sh["size_dt_struct"]):
        raise ValueError("struct growth does not match strings shift")
    if h["off_dt_strings"] != h["off_dt_struct"] + h["size_dt_struct"]:
        raise ValueError("struct not adjacent to strings")
    if h["totalsize"] != h["off_dt_strings"] + (
            sh["totalsize"] - sh["off_dt_strings"]):
        raise ValueError("unexpected totalsize growth")
    if data[40:h["off_dt_struct"]] != sd[40:sh["off_dt_struct"]]:
        raise ValueError("header reservation map/prefix changed")

    # Strings and trailing bytes must be byte-identical to stock.
    if h["size_dt_strings"] != sh["size_dt_strings"]:
        raise ValueError("strings size changed")
    if data[h["off_dt_strings"]:] != sd[sh["off_dt_strings"]:]:
        raise ValueError("strings/trailing bytes changed")

    # Expected output layout.
    images = _by_path(nodes, "/images")
    if [c["name"] for c in images["children"]] != [
            "orig", "fdt-mt8113-ao5", "kernel", "ramdisk"]:
        raise ValueError(
            f"unexpected /images layout: "
            f"{[c['name'] for c in images['children']]}")
    orig = _by_path(nodes, "/images/orig")
    if [c["name"] for c in orig["children"]] != ["kernel", "ramdisk"]:
        raise ValueError(
            f"unexpected /images/orig layout: "
            f"{[c['name'] for c in orig['children']]}")
    for path_name in ("/images/orig/kernel/hash", "/images/orig/ramdisk/hash",
                      "/images/kernel/hash", "/images/ramdisk/hash",
                      "/images/fdt-mt8113-ao5/hash"):
        _by_path(nodes, path_name)

    # Shadow nodes: stock image nodes with only `data` removed.
    sk = stock["kern"]
    sr = stock["rd"]
    sf = stock["fdt"]
    sk_bytes = _node_bytes(sd, sh, sk)
    sr_bytes = _node_bytes(sd, sh, sr)
    sf_bytes = _node_bytes(sd, sh, sf)
    expected_shadow_k = _strip_prop(
        sk_bytes, sk, _prop(sk, "data"))
    expected_shadow_r = _strip_prop(
        sr_bytes, sr, _prop(sr, "data"))
    nk_sh = _by_path(nodes, "/images/orig/kernel")
    nr_sh = _by_path(nodes, "/images/orig/ramdisk")
    if _node_bytes(data, h, nk_sh) != expected_shadow_k:
        raise ValueError("shadow kernel node differs from stock minus data")
    if _node_bytes(data, h, nr_sh) != expected_shadow_r:
        raise ValueError("shadow ramdisk node differs from stock minus data")
    if any(p["name"] == "data" for p in nk_sh["props"]):
        raise ValueError("shadow kernel still has data")
    if any(p["name"] == "data" for p in nr_sh["props"]):
        raise ValueError("shadow ramdisk still has data")
    if _node_bytes(data, h, _by_path(nodes, "/images/orig/kernel/hash")) != (
            _node_bytes(sd, sh, _by_path(stock["nodes"], "/images/kernel/hash"))):
        raise ValueError("shadow kernel hash node changed")
    if _node_bytes(data, h, _by_path(nodes, "/images/orig/ramdisk/hash")) != (
            _node_bytes(sd, sh, _by_path(stock["nodes"], "/images/ramdisk/hash"))):
        raise ValueError("shadow ramdisk hash node changed")

    # Active FDT node must be byte-identical to stock.
    if _node_bytes(data, h, _by_path(nodes, "/images/fdt-mt8113-ao5")) != sf_bytes:
        raise ValueError("active FDT node changed")

    # Active kernel/ramdisk nodes must match stock shape with new payloads.
    kern = _by_path(nodes, "/images/kernel")
    kern_hash = _by_path(nodes, "/images/kernel/hash")
    rd = _by_path(nodes, "/images/ramdisk")
    rd_hash = _by_path(nodes, "/images/ramdisk/hash")
    kernel, kernel_sha = _verify_image_node(
        data, h, kern, kern_hash, stock, sk,
        _by_path(stock["nodes"], "/images/kernel/hash"),
        expected_kernel_sha256)
    ramdisk, ramdisk_sha = _verify_image_node(
        data, h, rd, rd_hash, stock, sr,
        _by_path(stock["nodes"], "/images/ramdisk/hash"),
        expected_ramdisk_sha256)
    if len(kernel) < 40:
        raise ValueError("active kernel too short")
    if kernel[36:40] != ZIMAGE_MAGIC:
        raise ValueError(f"active kernel magic {kernel[36:40].hex()} != 18286f01")
    if _sha256(kernel[36:40]) != ZIMAGE_MAGIC_SHA256:
        raise ValueError("zImage magic hash mismatch")
    if not ramdisk:
        raise ValueError("active ramdisk is empty")

    # Config node unchanged.
    conf = _by_path(nodes, "/configurations/conf-mt8113-ao5")
    _verify_props_equal(
        data, h, conf, sd, sh, stock["conf"])
    if [p["name"] for p in conf["props"]] != [
            "description", "anti-rollback-version", "kernel", "ramdisk", "fdt"]:
        raise ValueError("unexpected config properties")

    # Signature node unchanged except hashed-nodes.
    sig = _by_path(nodes, "/configurations/conf-mt8113-ao5/signature")
    _verify_props_equal(
        data, h, sig, sd, sh, stock["sig"], skip=("hashed-nodes",))
    hn_val = _prop_value(data, h, _prop(sig, "hashed-nodes"))
    expected_hn = _expected_new_hashed_nodes(stock)
    if hn_val != expected_hn:
        raise ValueError("repointed hashed-nodes value mismatch")
    if len(hn_val) != 177 or _sha256(hn_val) != NEW_HASHED_NODES_SHA256:
        raise ValueError("repointed hashed-nodes pin mismatch")
    hn_prop = _prop(sig, "hashed-nodes")
    stack_hn = _prop(stock["sig"], "hashed-nodes")
    if hn_prop["nameoff"] != stack_hn["nameoff"]:
        raise ValueError("hashed-nodes nameoff changed")
    hs_val = _prop_value(data, h, _prop(sig, "hashed-strings"))
    if struct.unpack(">II", hs_val) != STOCK_HASHED_STRINGS:
        raise ValueError("hashed-strings value mismatch")
    if STOCK_HASHED_STRINGS[1] != h["size_dt_strings"]:
        raise ValueError("hashed-strings length != size_dt_strings")

    # Sidecars must be present and consistent.
    hn_sidecar = path.parent / (path.name + ".hashed-nodes")
    hs_sidecar = path.parent / (path.name + ".hashed-strings-len")
    if not hn_sidecar.is_file():
        raise ValueError(f"missing sidecar: {hn_sidecar}")
    if not hs_sidecar.is_file():
        raise ValueError(f"missing sidecar: {hs_sidecar}")
    if hn_sidecar.read_bytes() != hn_val:
        raise ValueError("hashed-nodes sidecar mismatch")
    if hs_sidecar.read_bytes() != b"219":
        raise ValueError("hashed-strings-len sidecar mismatch")

    if locked_wrapper:
        _verify_locked_wrapper(ramdisk)

    return {
        "sha256": _sha256(data),
        "size": len(data),
        "kernel_sha256": kernel_sha,
        "kernel_size": len(kernel),
        "ramdisk_sha256": ramdisk_sha,
        "ramdisk_size": len(ramdisk),
        "hashed_nodes_sha256": _sha256(hn_val),
    }


def stock_payloads(stock_fit=None):
    """Validate the pinned stock FIT and return (kernel_bytes, ramdisk_bytes)."""
    stock = _load_stock(stock_fit)
    data, h = stock["data"], stock["h"]
    kdata = _prop_value(data, h, _prop(stock["kern"], "data"))
    rdata = _prop_value(data, h, _prop(stock["rd"], "data"))
    if len(kdata) != STOCK_KERNEL_SIZE or _sha256(kdata) != STOCK_KERNEL_SHA256:
        raise ValueError("stock kernel payload pin mismatch")
    if len(rdata) != STOCK_RAMDISK_SIZE or _sha256(rdata) != STOCK_RAMDISK_SHA256:
        raise ValueError("stock ramdisk payload pin mismatch")
    if kdata[36:40] != ZIMAGE_MAGIC:
        raise ValueError("stock kernel zImage magic mismatch")
    return kdata, rdata


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fit", type=Path)
    ap.add_argument("--stock-fit", type=Path, default=DEFAULT_STOCK_FIT)
    ap.add_argument("--expected-kernel-sha256")
    ap.add_argument("--expected-ramdisk-sha256")
    ap.add_argument("--locked-wrapper", action="store_true")
    args = ap.parse_args()
    try:
        result = verify_fit(
            args.fit, stock_fit=args.stock_fit,
            expected_kernel_sha256=args.expected_kernel_sha256,
            expected_ramdisk_sha256=args.expected_ramdisk_sha256,
            locked_wrapper=args.locked_wrapper)
    except (OSError, ValueError) as error:
        raise SystemExit(f"verify failed: {error}")
    print(json.dumps(result, indent=2, sort_keys=True))
