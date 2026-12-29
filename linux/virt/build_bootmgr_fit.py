#!/usr/bin/env python3
"""Build the p1 boot-manager FIT from the owner's signed device FIT.

Owner-authorized CVE-2026-46728-class hashed-nodes layout (no dtc round-trip):

  * the signed /images/kernel and /images/ramdisk nodes are moved unchanged
    underneath a new /images/orig node in their original struct positions,
    with only their excluded `data` properties removed;
  * the signed /images/fdt-mt8113-ao5 node stays byte-identical and active;
  * new active /images/kernel and /images/ramdisk nodes with the new payloads
    and matching SHA-256 hash values are appended at the end of /images;
  * signature hashed-nodes entries are repointed to /images/orig/... so the
    stock signature still verifies over the original nodes, while the active
    /images/kernel and /images/ramdisk selected by the untouched config are
    the new payloads;
  * header offsets/totalsize are updated; strings and trailing bytes stay.

The output must fit the PW7 p1 partition (13,631,488 bytes). This script only
reads local files and writes private outputs under target/gpl-virt/.
"""
import argparse
import hashlib
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = Path("target/gpl-virt")
DEFAULT_STOCK_FIT = Path("/tmp/inklab-fit/fit-stock-dev.itb")
DEFAULT_STOCK_SHA256 = (
    "e7a242494d6fb271037b98e64bce287a410e279844ef1e01abd9a55c9255bccb")
DEFAULT_KERNEL = Path("target/gpl-repro/kernel-a-xz/zImage")
DEFAULT_RAMDISK = WORK / "bootmgr-prod/manager.cpio.xz"
DEFAULT_OUT = WORK / "bootmgr-prod/bootmgr.itb"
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


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_header(data):
    vals = struct.unpack(">10I", data[:40])
    h = dict(zip(HEADER_FIELDS, vals))
    assert h["magic"] == 0xD00DFEED, hex(h["magic"])
    assert h["off_dt_struct"] + h["size_dt_struct"] <= h["off_dt_strings"]
    assert h["off_dt_strings"] + h["size_dt_strings"] <= h["totalsize"] <= len(data)
    return h


def parse_struct(data, h):
    base = h["off_dt_struct"]
    strings = h["off_dt_strings"]
    size = h["size_dt_struct"]
    pos = 0
    stack = []
    nodes = []
    cur = None
    while pos < size:
        tag = struct.unpack(">I", data[base + pos:base + pos + 4])[0]
        if tag == FDT_BEGIN_NODE:
            raw = data[base + pos + 4:].split(b"\0", 1)[0]
            assert pos + 4 + len(raw) < size
            name = raw.decode("utf-8")
            parent_path = stack[-1]["path"] if stack else ""
            if parent_path == "" and name == "":
                path = "/"
            elif parent_path == "/":
                path = "/" + name
            else:
                path = parent_path + "/" + name
            padded = (len(raw) + 1 + 3) & ~3
            node = {"path": path, "name": name, "begin": pos, "props": [],
                    "parent": stack[-1] if stack else None}
            stack.append(node)
            nodes.append(node)
            cur = node
            pos += 4 + padded
        elif tag == FDT_END_NODE:
            node = stack.pop()
            node["end"] = pos + 4
            cur = stack[-1] if stack else None
            pos += 4
        elif tag == FDT_PROP:
            ln, noff = struct.unpack(">II", data[base + pos + 4:base + pos + 12])
            nm = data[strings + noff:].split(b"\0", 1)[0].decode("latin1")
            padded = (ln + 3) & ~3
            prop = {"name": nm, "pos": pos, "len": ln, "nameoff": noff,
                    "data_pos": pos + 12, "end": pos + 12 + padded}
            cur["props"].append(prop)
            pos = prop["end"]
        elif tag == FDT_NOP:
            pos += 4
        elif tag == FDT_END:
            pos += 4
            assert pos == size, (pos, size)
            return nodes, pos
        else:
            raise SystemExit(f"bad tag {tag:#x} at struct {pos}")
    raise SystemExit("no FDT_END")


def by_path(nodes, path):
    found = [n for n in nodes if n["path"] == path]
    assert len(found) == 1, (path, len(found))
    return found[0]


def prop(node, name):
    found = [p for p in node["props"] if p["name"] == name]
    assert len(found) == 1, (node["path"], name, len(found))
    return found[0]


def prop_value(data, h, p):
    base = h["off_dt_struct"]
    return data[base + p["data_pos"]:base + p["data_pos"] + p["len"]]


def begin_tag(name):
    raw = name.encode()
    pad = (len(raw) + 1 + 3) & ~3
    return struct.pack(">I", FDT_BEGIN_NODE) + raw + b"\0" * (pad - len(raw))


def strip_prop(node_bytes, p, node_begin):
    """Return node bytes with property p removed entirely."""
    a = p["pos"] - node_begin
    b = p["end"] - node_begin
    return node_bytes[:a] + node_bytes[b:]


def replace_image_node(node_bytes, node, hash_node, data_prop, hash_value_prop,
                       new_payload):
    """Copy an image node, replacing data payload and hash value payload."""
    new_hash = hashlib.sha256(new_payload).digest()
    splices = []
    # data property (header + padded payload)
    a = data_prop["pos"] - node["begin"]
    b = data_prop["end"] - node["begin"]
    padded = (len(new_payload) + 3) & ~3
    repl = (struct.pack(">III", FDT_PROP, len(new_payload), data_prop["nameoff"])
            + new_payload + b"\0" * (padded - len(new_payload)))
    splices.append((a, b, repl))
    # hash value payload
    assert hash_value_prop["len"] == 32
    ha = hash_value_prop["data_pos"] - node["begin"]
    hb = ha + 32
    splices.append((ha, hb, new_hash))
    splices.sort(key=lambda s: s[0])
    out = bytearray()
    cur = 0
    for a, b, repl in splices:
        assert a >= cur, (a, cur)
        out += node_bytes[cur:a]
        out += repl
        cur = b
    out += node_bytes[cur:]
    return bytes(out), new_hash


def build_fit_bytes(stock_bytes, kernel_new, ramdisk_new,
                    stock_sha256=DEFAULT_STOCK_SHA256):
    """Transform the stock FIT bytes around the new payloads.

    Returns a dict with the FIT bytes, sidecar values and summary fields so a
    caller (the p1 image builder) can iterate on layout-dependent inputs
    without writing files.
    """
    data = stock_bytes
    if sha256(data) != stock_sha256:
        raise SystemExit("stock FIT checksum mismatch")
    assert kernel_new and ramdisk_new

    h = parse_header(data)
    nodes, parsed_size = parse_struct(data, h)
    assert parsed_size == h["size_dt_struct"]
    base = h["off_dt_struct"]
    st = data[base:base + h["size_dt_struct"]]

    images = by_path(nodes, "/images")
    kern = by_path(nodes, "/images/kernel")
    kern_hash = by_path(nodes, "/images/kernel/hash")
    rd = by_path(nodes, "/images/ramdisk")
    rd_hash = by_path(nodes, "/images/ramdisk/hash")
    fdt_node = by_path(nodes, "/images/fdt-mt8113-ao5")
    conf = by_path(nodes, "/configurations/conf-mt8113-ao5")
    sig = by_path(nodes, "/configurations/conf-mt8113-ao5/signature")

    children = [c["name"] for c in nodes if c["parent"] is images]
    assert children == ["kernel", "ramdisk", "fdt-mt8113-ao5"], children
    assert [p["name"] for p in conf["props"]] == [
        "description", "anti-rollback-version", "kernel", "ramdisk", "fdt"], [
        p["name"] for p in conf["props"]]
    # Byte snapshots of the signed nodes.
    k_bytes = st[kern["begin"]:kern["end"]]
    r_bytes = st[rd["begin"]:rd["end"]]
    f_bytes = st[fdt_node["begin"]:fdt_node["end"]]

    # The stock image data and hash subnode must agree before transformation.
    for node, hnode in ((kern, kern_hash), (rd, rd_hash)):
        payload = prop_value(data, h, prop(node, "data"))
        hv = prop_value(data, h, prop(hnode, "value"))
        assert hv == hashlib.sha256(payload).digest(), node["path"]

    # Shadow nodes: the original signed image nodes with only `data` removed.
    shadow_k = strip_prop(k_bytes, prop(kern, "data"), kern["begin"])
    shadow_r = strip_prop(r_bytes, prop(rd, "data"), rd["begin"])
    assert b"orig" not in st[:kern["begin"]]

    # Active replacement nodes with the new payloads and hash values.
    new_k, new_k_hash = replace_image_node(
        k_bytes, kern, kern_hash, prop(kern, "data"),
        prop(kern_hash, "value"), kernel_new)
    new_r, new_r_hash = replace_image_node(
        r_bytes, rd, rd_hash, prop(rd, "data"),
        prop(rd_hash, "value"), ramdisk_new)

    # Repoint only hashed-nodes entries that cover the replaced image nodes.
    hn = prop(sig, "hashed-nodes")
    hn_val = prop_value(data, h, hn)
    entries = [x for x in hn_val.split(b"\0") if x]
    assert hn_val.endswith(b"\0")
    mapping = {
        b"/images/kernel": b"/images/orig/kernel",
        b"/images/kernel/hash": b"/images/orig/kernel/hash",
        b"/images/ramdisk": b"/images/orig/ramdisk",
        b"/images/ramdisk/hash": b"/images/orig/ramdisk/hash",
    }
    for old, new in mapping.items():
        assert old in entries and new not in entries, (old, new)
    new_entries = [mapping.get(e, e) for e in entries]
    new_hn_val = b"".join(x + b"\0" for x in new_entries)
    new_hn_padded = (len(new_hn_val) + 3) & ~3
    old_hn_padded = (hn["len"] + 3) & ~3
    assert hn["end"] - hn["pos"] == 12 + old_hn_padded
    new_hn_prop = (struct.pack(">III", FDT_PROP, len(new_hn_val), hn["nameoff"])
                   + new_hn_val + b"\0" * (new_hn_padded - len(new_hn_val)))

    orig_begin = begin_tag("orig")
    nop = struct.pack(">I", FDT_NOP)
    orig_end = struct.pack(">I", FDT_END_NODE)

    # Rebuild struct:
    #   st[:kernel.begin]                  (root + /images BEGIN/props)
    #   orig { shadow_kernel NOP shadow_ramdisk NOP }
    #   original fdt node bytes unchanged (active)
    #   new active kernel, new active ramdisk
    #   /images END_NODE + rest up to hashed-nodes prop
    #   new hashed-nodes prop + remainder
    new_struct = bytearray()
    new_struct += st[:kern["begin"]]
    new_struct += orig_begin
    new_struct += shadow_k
    new_struct += nop
    new_struct += shadow_r
    new_struct += nop
    new_struct += orig_end
    new_struct += f_bytes
    new_struct += new_k
    new_struct += new_r
    new_struct += st[images["end"] - 4:hn["pos"]]
    new_struct += new_hn_prop
    new_struct += st[hn["end"]:]
    new_struct = bytes(new_struct)

    new_h = dict(h)
    delta = len(new_struct) - h["size_dt_struct"]
    new_h["size_dt_struct"] = len(new_struct)
    new_h["off_dt_strings"] = h["off_dt_strings"] + delta
    new_h["totalsize"] = h["totalsize"] + delta
    hdr = bytearray(data[:40])
    struct.pack_into(">I", hdr, 4, new_h["totalsize"])
    struct.pack_into(">I", hdr, 8, new_h["off_dt_struct"])
    struct.pack_into(">I", hdr, 12, new_h["off_dt_strings"])
    struct.pack_into(">I", hdr, 16, new_h["off_mem_rsvmap"])
    struct.pack_into(">I", hdr, 32, new_h["size_dt_strings"])
    struct.pack_into(">I", hdr, 36, new_h["size_dt_struct"])
    rest = data[h["off_dt_strings"]:]
    out = bytes(hdr) + data[40:h["off_dt_struct"]] + new_struct + rest
    assert len(out) == new_h["totalsize"]
    assert len(out) <= P1_BYTES, (len(out), P1_BYTES)

    # ---------------- verification ----------------
    h2 = parse_header(out)
    nodes2, sz2 = parse_struct(out, h2)
    assert sz2 == h2["size_dt_struct"]
    assert out[h2["off_dt_strings"]:] == rest
    assert h2["size_dt_strings"] == h["size_dt_strings"]
    for k in ("magic", "off_dt_struct", "off_mem_rsvmap", "version",
              "last_comp_version", "boot_cpuid_phys", "size_dt_strings"):
        assert h2[k] == h[k], k

    images2 = by_path(nodes2, "/images")
    assert [c["name"] for c in nodes2 if c["parent"] is images2] == [
        "orig", "fdt-mt8113-ao5", "kernel", "ramdisk"]
    orig2 = by_path(nodes2, "/images/orig")
    assert [c["name"] for c in nodes2 if c["parent"] is orig2] == [
        "kernel", "ramdisk"]
    s2 = out[h2["off_dt_struct"]:h2["off_dt_struct"] + h2["size_dt_struct"]]
    k_sh = by_path(nodes2, "/images/orig/kernel")
    r_sh = by_path(nodes2, "/images/orig/ramdisk")
    k_sh_hash = by_path(nodes2, "/images/orig/kernel/hash")
    r_sh_hash = by_path(nodes2, "/images/orig/ramdisk/hash")
    assert s2[k_sh["begin"]:k_sh["end"]] == shadow_k
    assert s2[r_sh["begin"]:r_sh["end"]] == shadow_r
    assert "data" not in [p["name"] for p in k_sh["props"]]
    assert "data" not in [p["name"] for p in r_sh["props"]]
    assert prop_value(out, h2, prop(k_sh_hash, "value")) == prop_value(
        data, h, prop(kern_hash, "value"))
    assert prop_value(out, h2, prop(r_sh_hash, "value")) == prop_value(
        data, h, prop(rd_hash, "value"))

    k_new2 = by_path(nodes2, "/images/kernel")
    r_new2 = by_path(nodes2, "/images/ramdisk")
    assert prop_value(out, h2, prop(k_new2, "data")) == kernel_new
    assert prop_value(out, h2, prop(by_path(nodes2, "/images/kernel/hash"),
                                    "value")) == new_k_hash
    assert prop_value(out, h2, prop(r_new2, "data")) == ramdisk_new
    assert prop_value(out, h2, prop(by_path(nodes2, "/images/ramdisk/hash"),
                                    "value")) == new_r_hash

    fdt2 = by_path(nodes2, "/images/fdt-mt8113-ao5")
    assert s2[fdt2["begin"]:fdt2["end"]] == f_bytes

    conf2 = by_path(nodes2, "/configurations/conf-mt8113-ao5")
    assert [p["name"] for p in conf2["props"]] == [p["name"] for p in conf["props"]]
    for p in conf["props"]:
        assert prop_value(out, h2, prop(conf2, p["name"])) == prop_value(data, h, p), p["name"]
    sig2 = by_path(nodes2, "/configurations/conf-mt8113-ao5/signature")
    assert [p["name"] for p in sig2["props"]] == [p["name"] for p in sig["props"]]
    for p in sig["props"]:
        p2 = prop(sig2, p["name"])
        if p["name"] == "hashed-nodes":
            assert prop_value(out, h2, p2) == new_hn_val
        else:
            assert prop_value(out, h2, p2) == prop_value(data, h, p), p["name"]

    slen = struct.unpack(">II", prop_value(out, h2, prop(sig2, "hashed-strings")))[1]
    return {
        "out": out,
        "hashed_nodes": new_hn_val,
        "hashed_strings_len": slen,
        "stock_size": len(data),
        "stock_sha256": sha256(data),
        "stock_totalsize": h["totalsize"],
        "delta_struct": delta,
        "totalsize": new_h["totalsize"],
        "kernel_size": len(kernel_new),
        "kernel_sha256": new_k_hash.hex(),
        "ramdisk_size": len(ramdisk_new),
        "ramdisk_sha256": new_r_hash.hex(),
        "shadow_kernel_size": len(shadow_k),
        "shadow_ramdisk_size": len(shadow_r),
        "old_hashed_nodes_len": hn["len"],
        "new_hashed_nodes_len": len(new_hn_val),
    }


def write_fit(out_path, result):
    """Write the FIT bytes and its inspectable hashed-nodes sidecars."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(result["out"])
    (out_path.parent / (out_path.name + ".hashed-nodes")).write_bytes(
        result["hashed_nodes"])
    (out_path.parent / (out_path.name + ".hashed-strings-len")).write_text(
        str(result["hashed_strings_len"]))


def print_summary(result):
    out = result["out"]
    print(f"stock FIT: {result['stock_size']} bytes "
          f"sha256={result['stock_sha256']}")
    print(f"stock totalsize={result['stock_totalsize']}")
    print(f"delta_struct={result['delta_struct']} new totalsize="
          f"{result['totalsize']} ({result['totalsize']/1024/1024:.3f} MiB)")
    print(f"output FIT: {len(out)} bytes sha256={sha256(out)} "
          f"p1_slack={P1_BYTES - len(out)}")
    print(f"shadow kernel node {result['shadow_kernel_size']} bytes; "
          f"shadow ramdisk node {result['shadow_ramdisk_size']} bytes")
    print(f"active kernel {result['kernel_size']} bytes "
          f"sha256={result['kernel_sha256']}")
    print(f"active ramdisk {result['ramdisk_size']} bytes "
          f"sha256={result['ramdisk_sha256']}")
    print(f"old hashed-nodes len={result['old_hashed_nodes_len']} "
          f"new len={result['new_hashed_nodes_len']}")


def build(stock_path, kernel_path, ramdisk_path, out_path,
          stock_sha256=DEFAULT_STOCK_SHA256):
    stock_bytes = stock_path.read_bytes()
    if sha256(stock_bytes) != stock_sha256:
        raise SystemExit(f"stock FIT checksum mismatch: {stock_path}")
    result = build_fit_bytes(stock_bytes, kernel_path.read_bytes(),
                             ramdisk_path.read_bytes(), stock_sha256)
    write_fit(out_path, result)
    print_summary(result)
    return result["out"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-fit", type=Path, default=DEFAULT_STOCK_FIT)
    parser.add_argument("--stock-sha256", default=DEFAULT_STOCK_SHA256)
    parser.add_argument("--kernel", type=Path, default=ROOT / DEFAULT_KERNEL)
    parser.add_argument("--ramdisk", type=Path, default=ROOT / DEFAULT_RAMDISK)
    parser.add_argument("--out", type=Path, default=ROOT / DEFAULT_OUT)
    parser.add_argument("--expect-kernel-sha256")
    parser.add_argument("--expect-ramdisk-sha256")
    args = parser.parse_args()

    kernel = args.kernel.read_bytes()
    ramdisk = args.ramdisk.read_bytes()
    if args.expect_kernel_sha256 and sha256(kernel) != args.expect_kernel_sha256:
        raise SystemExit("kernel checksum mismatch")
    if args.expect_ramdisk_sha256 and sha256(ramdisk) != args.expect_ramdisk_sha256:
        raise SystemExit("ramdisk checksum mismatch")

    out = build(args.stock_fit, args.kernel, args.ramdisk, args.out,
                args.stock_sha256)
    manifest = args.out.parent / "bootmgr-fit.sha256"
    lines = [
        f"{sha256(out)}  {args.out.name}",
        f"{sha256(kernel)}  kernel",
        f"{sha256(ramdisk)}  ramdisk",
        f"{args.stock_sha256}  stock-fit",
    ]
    manifest.write_text("\n".join(lines) + "\n")
    print(f"manifest: {manifest}")


if __name__ == "__main__":
    main()
