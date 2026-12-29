#!/usr/bin/env python3
"""Verify a built p1 boot-manager FIT and raw p1 image against pinned inputs.

This module is deliberately strict: any malformed FDT/FIT, unexpected node
layout, hash mismatch, shadow-node difference, sidecar mismatch, invalid
initramfs archive layout or unexpected payload bytes raises ValueError.
It only reads local files.
"""
import hashlib
import lzma
import struct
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
XZ_MAGIC = b"\xfd7zXZ\x00"

# Stock decompressed Image (inside the owner zImage / rebuilt XZ zImage).
STOCK_IMAGE_SIZE = 20351356
STOCK_IMAGE_SHA256 = (
    "602383217aaded436fbdbc9cf78ffeea2a95c8f4eff31397a8e38df412118ff4")

# Production manager /init pin (manager-store-init).
PROD_MANAGER_INIT_SIZE = 21844
PROD_MANAGER_INIT_SHA256 = (
    "b132c64d5476a66ae8117a5da50028e32f941a31fa3bc7b82eb3246cc415c046")

# Deterministic stock initrd XZ encoding.
PROD_STOCK_INITRD_XZ_SIZE = 1773640
PROD_STOCK_INITRD_XZ_SHA256 = (
    "31938389eb4d4bd06b657676f98e33369a80799496e8529d8c15a39b148a694a")

# Asset pins shared by the production manager and the locked wrapper fixture.
ASSET_PINS = (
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
)

# Production p1 layout and payload pins.  Filled in after the p1-xz build.
PROD_CONF_SIZE = 491
PROD_CONF_SHA256 = (
    "6f076fbe6ae6e637a0a1d73ce92de4aef8e836865ebf630fce8975c4b02bc1f2")
PROD_OFF_K = 6590464
PROD_OFF_R = 11575296
PROD_STOCK_KERNEL_XZ_SIZE = 4984144
PROD_STOCK_KERNEL_XZ_SHA256 = (
    "2840b3c8ec7fd1464f1b8ac85743db10a7fb95eee8236583e05e3dd53835a5a9")
PROD_MANAGER_XZ_SIZE = 1531360
PROD_MANAGER_XZ_SHA256 = (
    "eb47381ac394386453586f98e5b40e35ae657f3a57493a825b9b6cd57356b86b")
KERNEL_A_XZ_SIZE = 4978720
KERNEL_A_XZ_SHA256 = (
    "b91b014d936b6acdb0af77807107ccc3748b9f7624ed5c978c4dbaf9df67357e")
KERNEL_A_XZ_OFFSET = 25924
KERNEL_A_IMAGE_SIZE = 20348540
KERNEL_A_IMAGE_SHA256 = (
    "7abee1067d6405c254a31a9d5fcf86445463a5e955b61bea6552a725013f902e")
KERNEL_A_POST_TRAILER_SIZE = 60
KERNEL_A_POST_TRAILER_SHA256 = (
    "4163eb07e06a8a119659ea23bace16f39ee2e6b31d5c25cdec0eb4a5627e4285")
STOCK_KERNEL_XZ_OFFSET = 25924
STOCK_KERNEL_POST_TRAILER_SIZE = 60
STOCK_KERNEL_POST_TRAILER_SHA256 = (
    "94928f536a9ff5965f891e9351d79264e30263f18299e5fccdb92fb61ce60431")
LOCKED_WRAPPER_XZ_SIZE = 1531672
LOCKED_WRAPPER_XZ_SHA256 = (
    "ca44680aa9a05dcd0070cdad95f693631bffa8319cc768712c64adc10ab9caaa")
LOCKED_WRAPPER_ARCHIVE_SIZE = 2628096
LOCKED_WRAPPER_ARCHIVE_SHA256 = (
    "4680534084bfc14e82b52ebede3007015b8ce08efc742d2bd60377488e85e3d5")

CONF_KEYS = (
    "STORE_DEV", "STORE_OFFSET", "STORE_MOUNT", "LIMIT", "STATE_FILE",
    "REQUEST_FILE", "TARGET_CONFIG", "P1_DEV", "P1_BYTES",
    "STOCK_KERNEL_OFFSET", "STOCK_KERNEL_SIZE", "STOCK_KERNEL_SHA256",
    "STOCK_INITRD_OFFSET", "STOCK_INITRD_SIZE", "STOCK_INITRD_SHA256",
)
PROD_CONF_FIXED = (
    ("STORE_DEV", "/dev/mmcblk0p10"),
    ("STORE_OFFSET", "8192"),
    ("STORE_MOUNT", "/mnt/userstore"),
    ("LIMIT", "3"),
    ("STATE_FILE", "inklab/bootmgr.state"),
    ("REQUEST_FILE", "inklab/request"),
    ("TARGET_CONFIG", "inklab/target.conf"),
    ("P1_DEV", "/dev/mmcblk0p1"),
    ("P1_BYTES", "13631488"),
)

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

# Deterministic newc archive layout (gen_init_cpio order).
NEWC_DIRS = (
    "bin", "dev", "etc", "lib", "mnt", "proc", "sbin", "sys", "tmp", "usr",
    "usr/sbin", "usr/lib",
)
NEWC_BASE_INO = 721
NEWC_NODES = (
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
LOCKED_WRAPPER_INIT_SIZE = 121
LOCKED_WRAPPER_INIT_SHA256 = (
    "d324ffd365f8632171b2957cb9b07af0d6258c8c8f442ed0fa64ae7f3d061b21")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _require_pin(name, value):
    if value is None:
        raise ValueError(f"pin {name} is not configured")
    return value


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


def _decode_xz_strict(data):
    """Decode exactly one XZ stream with no trailing bytes."""
    if not data.startswith(XZ_MAGIC):
        raise ValueError("data does not start with XZ magic")
    obj = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    try:
        out = obj.decompress(data)
    except lzma.LZMAError as error:
        raise ValueError(f"XZ decode error: {error}") from None
    if not obj.eof:
        raise ValueError("truncated XZ stream")
    if obj.unused_data:
        raise ValueError("trailing bytes after XZ stream")
    return out


def _parse_newc_strict(raw):
    """Parse a deterministic newc archive with strict layout validation.

    Checks: 512-byte multiple with zero padding after trailer, header fields,
    name/data zero padding, unique relative names, trailer fields and no bytes
    after the trailer other than zero padding to the next 512 boundary.
    """
    if len(raw) == 0 or len(raw) % 512:
        raise ValueError(f"newc archive length {len(raw)} not a 512 multiple")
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
    expected_total = (pos + 511) & ~511
    if len(raw) != expected_total:
        raise ValueError(
            f"newc archive size {len(raw)} != 512-aligned trailer end "
            f"{expected_total}")
    if any(b != 0 for b in raw[pos:]):
        raise ValueError("non-zero bytes after newc trailer")
    return records


def _verify_newc_layout(raw, files, *, label):
    records = _parse_newc_strict(raw)
    if not records or records[-1]["name"] != "TRAILER!!!":
        raise ValueError(f"{label}: missing newc trailer")
    trailer = records[-1]
    body = records[:-1]
    if (trailer["ino"] != 0 or trailer["mode"] != 0 or trailer["uid"] != 0 or
            trailer["gid"] != 0 or trailer["nlink"] != 1 or
            trailer["mtime"] != 0 or trailer["size"] != 0 or
            trailer["devmaj"] != 0 or trailer["devmin"] != 0 or
            trailer["rdevmaj"] != 0 or trailer["rdevmin"] != 0 or
            trailer["check"] != 0):
        raise ValueError(f"{label}: unexpected newc trailer fields")

    expected = []
    for name in NEWC_DIRS:
        expected.append({
            "name": name, "mode": 0o040755, "nlink": 2, "size": 0,
            "rdev": (0, 0), "kind": "dir",
        })
    for name, mode, rmaj, rmin in NEWC_NODES:
        expected.append({
            "name": name, "mode": mode, "nlink": 1, "size": 0,
            "rdev": (rmaj, rmin), "kind": "node",
        })
    for name, mode, size, sha in files:
        expected.append({
            "name": name, "mode": mode, "nlink": 1, "size": size,
            "rdev": (0, 0), "sha": sha, "kind": "file",
        })
    if len(body) != len(expected):
        raise ValueError(
            f"{label}: {len(body)} entries, expected {len(expected)}")
    for index, (rec, exp) in enumerate(zip(body, expected)):
        name = exp["name"]
        if rec["name"] != name:
            raise ValueError(
                f"{label}: entry order mismatch at {index}: "
                f"{rec['name']!r} != {name!r}")
        if rec["ino"] != NEWC_BASE_INO + index:
            raise ValueError(f"{label}: ino mismatch for {name}: {rec['ino']}")
        if rec["mode"] != exp["mode"]:
            raise ValueError(f"{label}: mode mismatch for {name}")
        if rec["uid"] != 0 or rec["gid"] != 0:
            raise ValueError(f"{label}: owner mismatch for {name}")
        if rec["nlink"] != exp["nlink"]:
            raise ValueError(f"{label}: nlink mismatch for {name}")
        if rec["mtime"] != 0:
            raise ValueError(f"{label}: mtime mismatch for {name}")
        if (rec["devmaj"], rec["devmin"]) != (3, 1):
            raise ValueError(f"{label}: dev mismatch for {name}")
        if (rec["rdevmaj"], rec["rdevmin"]) != exp["rdev"]:
            raise ValueError(f"{label}: rdev mismatch for {name}")
        if rec["check"] != 0:
            raise ValueError(f"{label}: check mismatch for {name}")
        if rec["size"] != exp["size"]:
            raise ValueError(f"{label}: size mismatch for {name}")
        if exp["kind"] == "file":
            if _sha256(rec["data"]) != exp["sha"]:
                raise ValueError(f"{label}: content hash mismatch for {name}")
        elif rec["data"]:
            raise ValueError(f"{label}: non-file entry has data: {name}")
    return records


def _parse_conf(data):
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("bootmgr.conf is not ASCII") from None
    if not text.endswith("\n") or "\r" in text:
        raise ValueError("bootmgr.conf line ending malformed")
    values = []
    for line in text.split("\n")[:-1]:
        if "=" not in line:
            raise ValueError(f"bootmgr.conf bad line: {line!r}")
        key, value = line.split("=", 1)
        values.append((key, value))
    if tuple(k for k, _ in values) != CONF_KEYS:
        raise ValueError("bootmgr.conf keys/order mismatch")
    return dict(values), text


def _expected_conf_text():
    off_k = _require_pin("PROD_OFF_K", PROD_OFF_K)
    off_r = _require_pin("PROD_OFF_R", PROD_OFF_R)
    ksize = _require_pin("PROD_STOCK_KERNEL_XZ_SIZE", PROD_STOCK_KERNEL_XZ_SIZE)
    ksha = _require_pin("PROD_STOCK_KERNEL_XZ_SHA256", PROD_STOCK_KERNEL_XZ_SHA256)
    isize = _require_pin("PROD_STOCK_INITRD_XZ_SIZE", PROD_STOCK_INITRD_XZ_SIZE)
    isha = _require_pin("PROD_STOCK_INITRD_XZ_SHA256", PROD_STOCK_INITRD_XZ_SHA256)
    fixed = dict(PROD_CONF_FIXED)
    ordered = [
        ("STORE_DEV", fixed["STORE_DEV"]),
        ("STORE_OFFSET", fixed["STORE_OFFSET"]),
        ("STORE_MOUNT", fixed["STORE_MOUNT"]),
        ("LIMIT", fixed["LIMIT"]),
        ("STATE_FILE", fixed["STATE_FILE"]),
        ("REQUEST_FILE", fixed["REQUEST_FILE"]),
        ("TARGET_CONFIG", fixed["TARGET_CONFIG"]),
        ("P1_DEV", fixed["P1_DEV"]),
        ("P1_BYTES", fixed["P1_BYTES"]),
        ("STOCK_KERNEL_OFFSET", str(off_k)),
        ("STOCK_KERNEL_SIZE", str(ksize)),
        ("STOCK_KERNEL_SHA256", ksha),
        ("STOCK_INITRD_OFFSET", str(off_r)),
        ("STOCK_INITRD_SIZE", str(isize)),
        ("STOCK_INITRD_SHA256", isha),
    ]
    return "".join(f"{k}={v}\n" for k, v in ordered).encode("ascii")


def _verify_production_conf(data):
    size_pin = _require_pin("PROD_CONF_SIZE", PROD_CONF_SIZE)
    sha_pin = _require_pin("PROD_CONF_SHA256", PROD_CONF_SHA256)
    if len(data) != size_pin:
        raise ValueError(f"bootmgr.conf size {len(data)} != {size_pin}")
    if _sha256(data) != sha_pin:
        raise ValueError("bootmgr.conf checksum mismatch")
    expected = _expected_conf_text()
    if data != expected:
        raise ValueError("bootmgr.conf does not match pinned layout")
    values, _ = _parse_conf(data)
    return values


def _verify_production_manager(ramdisk):
    size_pin = _require_pin("PROD_MANAGER_XZ_SIZE", PROD_MANAGER_XZ_SIZE)
    sha_pin = _require_pin("PROD_MANAGER_XZ_SHA256", PROD_MANAGER_XZ_SHA256)
    if len(ramdisk) != size_pin:
        raise ValueError(
            f"production manager XZ size {len(ramdisk)} != {size_pin}")
    if _sha256(ramdisk) != sha_pin:
        raise ValueError("production manager XZ checksum mismatch")
    raw = _decode_xz_strict(ramdisk)
    conf_size = _require_pin("PROD_CONF_SIZE", PROD_CONF_SIZE)
    conf_sha = _require_pin("PROD_CONF_SHA256", PROD_CONF_SHA256)
    files = [
        ("init", 0o100755, PROD_MANAGER_INIT_SIZE, PROD_MANAGER_INIT_SHA256),
    ]
    files.extend(ASSET_PINS)
    files.append(("etc/bootmgr.conf", 0o100644, conf_size, conf_sha))
    records = _verify_newc_layout(raw, files, label="production manager")
    conf_rec = next(r for r in records if r["name"] == "etc/bootmgr.conf")
    _verify_production_conf(conf_rec["data"])
    return {"archive_size": len(raw), "conf_size": len(conf_rec["data"])}


def _verify_locked_wrapper(ramdisk):
    size_pin = _require_pin("LOCKED_WRAPPER_XZ_SIZE", LOCKED_WRAPPER_XZ_SIZE)
    sha_pin = _require_pin("LOCKED_WRAPPER_XZ_SHA256", LOCKED_WRAPPER_XZ_SHA256)
    if len(ramdisk) != size_pin:
        raise ValueError(
            f"locked wrapper XZ size {len(ramdisk)} != {size_pin}")
    if _sha256(ramdisk) != sha_pin:
        raise ValueError("locked wrapper XZ checksum mismatch")
    raw = _decode_xz_strict(ramdisk)
    arch_size = _require_pin(
        "LOCKED_WRAPPER_ARCHIVE_SIZE", LOCKED_WRAPPER_ARCHIVE_SIZE)
    arch_sha = _require_pin(
        "LOCKED_WRAPPER_ARCHIVE_SHA256", LOCKED_WRAPPER_ARCHIVE_SHA256)
    if len(raw) != arch_size or _sha256(raw) != arch_sha:
        raise ValueError("locked wrapper archive pin mismatch")
    conf_size = _require_pin("PROD_CONF_SIZE", PROD_CONF_SIZE)
    conf_sha = _require_pin("PROD_CONF_SHA256", PROD_CONF_SHA256)
    files = [
        ("init", 0o100755, LOCKED_WRAPPER_INIT_SIZE,
         LOCKED_WRAPPER_INIT_SHA256),
        ("real-init", 0o100755, PROD_MANAGER_INIT_SIZE,
         PROD_MANAGER_INIT_SHA256),
    ]
    files.extend(ASSET_PINS)
    files.append(("etc/bootmgr.conf", 0o100644, conf_size, conf_sha))
    records = _verify_newc_layout(raw, files, label="locked wrapper")
    init_rec = next(r for r in records if r["name"] == "init")
    if init_rec["data"] != LOCKED_WRAPPER_INIT:
        raise ValueError("locked wrapper /init text mismatch")
    conf_rec = next(r for r in records if r["name"] == "etc/bootmgr.conf")
    _verify_production_conf(conf_rec["data"])
    return {"archive_size": len(raw), "conf_size": len(conf_rec["data"])}


def _verify_kernel_xz(data, *, label, size_pin, sha_pin, xz_offset_pin,
                      image_size_pin, image_sha_pin, post_size_pin,
                      post_sha_pin):
    """Strictly verify an ARM XZ-compressed zImage from the p1 build."""
    if len(data) != _require_pin(f"{label}_SIZE", size_pin):
        raise ValueError(f"{label} size mismatch: {len(data)} != {size_pin}")
    if _sha256(data) != _require_pin(f"{label}_SHA256", sha_pin):
        raise ValueError(f"{label} checksum mismatch")
    if len(data) < 64:
        raise ValueError(f"{label} too short")
    if data[36:40] != ZIMAGE_MAGIC:
        raise ValueError(f"{label} zImage magic mismatch")
    start, end = struct.unpack("<II", data[0x28:0x30])
    if start != 0 or end != len(data):
        raise ValueError(
            f"{label} zImage header start/end {start}/{end} != 0/{len(data)}")
    xz_offset = _require_pin(f"{label}_XZ_OFFSET", xz_offset_pin)
    if xz_offset <= 64 or xz_offset >= len(data):
        raise ValueError(f"{label} XZ offset out of range: {xz_offset}")
    if data[xz_offset:xz_offset + len(XZ_MAGIC)] != XZ_MAGIC:
        raise ValueError(f"{label} missing XZ magic at offset {xz_offset}")
    obj = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    try:
        image = obj.decompress(data[xz_offset:])
    except lzma.LZMAError as error:
        raise ValueError(f"{label} embedded XZ error: {error}") from None
    if not obj.eof:
        raise ValueError(f"{label} embedded XZ stream truncated")
    tail = obj.unused_data
    if len(tail) < 4:
        raise ValueError(f"{label} missing piggy size trailer")
    trailer_size = struct.unpack("<I", tail[:4])[0]
    if trailer_size != len(image):
        raise ValueError(
            f"{label} size trailer {trailer_size} != {len(image)}")
    post = tail[4:]
    if len(post) != _require_pin(
            f"{label}_POST_TRAILER_SIZE", post_size_pin):
        raise ValueError(
            f"{label} post-trailer size {len(post)} != {post_size_pin}")
    if _sha256(post) != _require_pin(
            f"{label}_POST_TRAILER_SHA256", post_sha_pin):
        raise ValueError(f"{label} post-trailer checksum mismatch")
    if len(image) != _require_pin(f"{label}_IMAGE_SIZE", image_size_pin):
        raise ValueError(
            f"{label} decompressed Image size {len(image)} != {image_size_pin}")
    if _sha256(image) != _require_pin(
            f"{label}_IMAGE_SHA256", image_sha_pin):
        raise ValueError(f"{label} decompressed Image checksum mismatch")
    return {"xz_offset": xz_offset, "image_size": len(image),
            "post_trailer_size": len(post)}


def _verify_kernel_a_xz(data):
    return _verify_kernel_xz(
        data, label="kernel A",
        size_pin=KERNEL_A_XZ_SIZE, sha_pin=KERNEL_A_XZ_SHA256,
        xz_offset_pin=KERNEL_A_XZ_OFFSET,
        image_size_pin=KERNEL_A_IMAGE_SIZE,
        image_sha_pin=KERNEL_A_IMAGE_SHA256,
        post_size_pin=KERNEL_A_POST_TRAILER_SIZE,
        post_sha_pin=KERNEL_A_POST_TRAILER_SHA256)


def _verify_stock_kernel_xz(data):
    return _verify_kernel_xz(
        data, label="stock kernel XZ",
        size_pin=PROD_STOCK_KERNEL_XZ_SIZE,
        sha_pin=PROD_STOCK_KERNEL_XZ_SHA256,
        xz_offset_pin=STOCK_KERNEL_XZ_OFFSET,
        image_size_pin=STOCK_IMAGE_SIZE,
        image_sha_pin=STOCK_IMAGE_SHA256,
        post_size_pin=STOCK_KERNEL_POST_TRAILER_SIZE,
        post_sha_pin=STOCK_KERNEL_POST_TRAILER_SHA256)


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


def _verify_fit_data(data, *, stock_fit=None, expected_kernel_sha256=None,
                     expected_ramdisk_sha256=None, locked_wrapper=False,
                     production=True):
    """Strictly verify FIT bytes; return (summary, kernel_bytes, ramdisk_bytes)."""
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

    if production:
        _verify_kernel_a_xz(kernel)
        if locked_wrapper:
            _verify_locked_wrapper(ramdisk)
        else:
            _verify_production_manager(ramdisk)
    if expected_kernel_sha256 is not None and kernel_sha != expected_kernel_sha256:
        raise ValueError(
            f"kernel checksum mismatch: {kernel_sha} != {expected_kernel_sha256}")
    if expected_ramdisk_sha256 is not None and ramdisk_sha != expected_ramdisk_sha256:
        raise ValueError(
            f"ramdisk checksum mismatch: {ramdisk_sha} != {expected_ramdisk_sha256}")

    summary = {
        "sha256": _sha256(data),
        "size": len(data),
        "kernel_sha256": kernel_sha,
        "kernel_size": len(kernel),
        "ramdisk_sha256": ramdisk_sha,
        "ramdisk_size": len(ramdisk),
        "hashed_nodes_sha256": _sha256(hn_val),
    }
    return summary, kernel, ramdisk


def verify_fit(path, *, stock_fit=None, expected_kernel_sha256=None,
               expected_ramdisk_sha256=None, locked_wrapper=False,
               production=True):
    """Strictly verify a boot-manager FIT; return summary dict or raise ValueError."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"FIT missing: {path}")
    data = path.read_bytes()
    summary, kernel, ramdisk = _verify_fit_data(
        data, stock_fit=stock_fit,
        expected_kernel_sha256=expected_kernel_sha256,
        expected_ramdisk_sha256=expected_ramdisk_sha256,
        locked_wrapper=locked_wrapper, production=production)

    h = _parse_header(data)
    nodes = _parse_struct(data, h)
    sig = _by_path(nodes, "/configurations/conf-mt8113-ao5/signature")
    hn_val = _prop_value(data, h, _prop(sig, "hashed-nodes"))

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
    return summary


def verify_p1_image(image, *, stock_fit=None, locked_wrapper=False,
                    stock_fit_path=None):
    """Strictly verify a complete p1 partition image.

    `image` may be a Path or raw bytes.  Checks the FIT at offset 0, zero
    padding, the embedded stock kernel XZ zImage slice, zero padding, the
    stock initrd XZ slice, zero trailing bytes and cross-checks against the
    pinned production layout.
    """
    if isinstance(image, (str, bytes)):
        if isinstance(image, bytes):
            data = image
            image_path = None
        else:
            image_path = Path(image)
            if not image_path.is_file():
                raise ValueError(f"p1 image missing: {image_path}")
            data = image_path.read_bytes()
    else:
        image_path = Path(image)
        if not image_path.is_file():
            raise ValueError(f"p1 image missing: {image_path}")
        data = image_path.read_bytes()
    if len(data) != P1_BYTES:
        raise ValueError(f"p1 image size {len(data)} != {P1_BYTES}")
    if len(data) < 40 or data[:4] != bytes.fromhex("d00dfeed"):
        raise ValueError("p1 image does not start with an FDT")
    fit_size = struct.unpack(">I", data[4:8])[0]
    if fit_size < 40 or fit_size > P1_BYTES:
        raise ValueError(f"p1 FIT totalsize out of range: {fit_size}")
    fit_bytes = data[:fit_size]
    summary, kernel, ramdisk = _verify_fit_data(
        fit_bytes, stock_fit=stock_fit, locked_wrapper=locked_wrapper,
        production=True)

    off_k = _require_pin("PROD_OFF_K", PROD_OFF_K)
    off_r = _require_pin("PROD_OFF_R", PROD_OFF_R)
    ksize = _require_pin("PROD_STOCK_KERNEL_XZ_SIZE", PROD_STOCK_KERNEL_XZ_SIZE)
    isize = _require_pin("PROD_STOCK_INITRD_XZ_SIZE", PROD_STOCK_INITRD_XZ_SIZE)
    if fit_size > off_k:
        raise ValueError(f"FIT {fit_size} overlaps kernel offset {off_k}")
    if any(data[fit_size:off_k]):
        raise ValueError("non-zero padding between FIT and stock kernel")
    if off_k % 4096 or off_r % 4096:
        raise ValueError("pinned p1 offsets not 4096-aligned")
    if off_k + ksize > off_r:
        raise ValueError("stock kernel slice overlaps initrd offset")
    if off_r + isize > P1_BYTES:
        raise ValueError("stock initrd slice exceeds p1 image")
    stock_kernel = data[off_k:off_k + ksize]
    _verify_stock_kernel_xz(stock_kernel)
    if any(data[off_k + ksize:off_r]):
        raise ValueError("non-zero padding between stock kernel and initrd")
    stock_initrd = data[off_r:off_r + isize]
    if len(stock_initrd) != PROD_STOCK_INITRD_XZ_SIZE:
        raise ValueError("stock initrd slice size mismatch")
    if _sha256(stock_initrd) != _require_pin(
            "PROD_STOCK_INITRD_XZ_SHA256", PROD_STOCK_INITRD_XZ_SHA256):
        raise ValueError("stock initrd slice checksum mismatch")
    raw_initrd = _decode_xz_strict(stock_initrd)
    if len(raw_initrd) != STOCK_RAMDISK_SIZE or _sha256(raw_initrd) != STOCK_RAMDISK_SHA256:
        raise ValueError("stock initrd decoded pin mismatch")
    if any(data[off_r + isize:]):
        raise ValueError("non-zero p1 trailing padding")
    # Cross-check the config embedded in the manager against the slices.
    _verify_production_conf(_expected_conf_text())
    return {
        "sha256": _sha256(data),
        "size": len(data),
        "fit_sha256": summary["sha256"],
        "fit_size": fit_size,
        "kernel_sha256": summary["kernel_sha256"],
        "ramdisk_sha256": summary["ramdisk_sha256"],
        "off_k": off_k,
        "off_r": off_r,
        "stock_kernel_size": ksize,
        "stock_initrd_size": isize,
        "slack": P1_BYTES - off_r - isize,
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
    ap.add_argument("fit", type=Path, nargs="?")
    ap.add_argument("--stock-fit", type=Path, default=DEFAULT_STOCK_FIT)
    ap.add_argument("--p1-image", type=Path)
    ap.add_argument("--expected-kernel-sha256")
    ap.add_argument("--expected-ramdisk-sha256")
    ap.add_argument("--locked-wrapper", action="store_true")
    args = ap.parse_args()
    if args.fit is None and args.p1_image is None:
        ap.error("provide a FIT path or --p1-image")
    out = {}
    try:
        if args.fit is not None:
            out["fit"] = verify_fit(
                args.fit, stock_fit=args.stock_fit,
                expected_kernel_sha256=args.expected_kernel_sha256,
                expected_ramdisk_sha256=args.expected_ramdisk_sha256,
                locked_wrapper=args.locked_wrapper)
        if args.p1_image is not None:
            out["p1"] = verify_p1_image(
                args.p1_image, stock_fit=args.stock_fit,
                locked_wrapper=args.locked_wrapper)
    except (OSError, ValueError) as error:
        raise SystemExit(f"verify failed: {error}")
    print(json.dumps(out, indent=2, sort_keys=True))
