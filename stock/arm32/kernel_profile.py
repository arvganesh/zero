"""Redacted, read-only structural check for the archived Amaro FIT profile.

A match does not establish authenticity, a firmware version or a boot path.
Nothing is executed, decompressed, extracted or transferred.
"""
import struct

from qemu import ram_map
from . import layout
from .private_file import MAX_READ

START, END, _ = layout.CAPTURE[0]
SIZE = (END - START) * layout.SECTOR
TREE_LIMIT = 512 << 10
CONFIG = b"conf-mt8113-ao5\0"
BINDINGS = {b"falcon_blk\0": "falcon_blk",
            b"mediatek,mt8518-mmc\0mediatek,mt8516-mmc\0": "mediatek-mmc"}


def _tree(raw, budget):
    # Bound both the input bytes and the number of structural elements.
    if (len(raw) < 56 or struct.unpack_from(">I", raw, 16)[0] != 40
            or struct.unpack_from(">I", raw, 8)[0] > 4096
            or struct.unpack_from(">I", raw, 32)[0] > 65536):
        raise ValueError
    for _ in ram_map.reservations(raw):
        pass
    return ram_map._nodes(raw, max_tokens=budget)


def _component(tree, name, kind, load, limit):
    image = tree["/images/" + name]
    if (image["type"] != kind or image["arch"] != b"arm\0"
            or image["compression"] != b"none\0" or image["load"] != struct.pack(">I", load)
            or "data-offset" in image or "data-position" in image or "data-size" in image
            or not 0 < len(image["data"]) <= limit):
        raise ValueError
    return image


def _match(raw):
    tree = _tree(raw, 2048)
    config = tree["/configurations/conf-mt8113-ao5"]
    if (tree[""]["#address-cells"] != struct.pack(">I", 1)
            or tree["/configurations"]["default"] != CONFIG or config["kernel"] != b"kernel\0"
            or config["ramdisk"] != b"ramdisk\0" or config["fdt"] != b"fdt-mt8113-ao5\0"):
        raise ValueError
    image = _component(tree, "kernel", b"kernel\0", 0x40008000, SIZE)
    archive = _component(tree, "ramdisk", b"ramdisk\0", 0x44080000, 0x44400000 - 0x44080000)
    dtb = _component(tree, "fdt-mt8113-ao5", b"flat_dt\0", 0x44000000, TREE_LIMIT)
    if (image["os"] != b"linux\0" or image["entry"] != image["load"]
            or archive["os"] != b"linux\0" or len(archive["data"]) < 110
            or archive["data"][:6] != b"070701"):
        raise ValueError
    kernel = image["data"]
    if len(kernel) < 48 or struct.unpack_from("<3I", kernel, 36) != (0x016f2818, 0, len(kernel)):
        raise ValueError
    hardware = _tree(dtb["data"], 32768)
    panel = hardware["/hwtcon_v2@14000000/epd"]
    if (hardware[""]["model"] != b"MT8113 Bellatrix device for AO5\0"
            or hardware["/memory@40000000"]["reg"] != struct.pack(">QQ", 0x40000000, 1 << 30)
            or panel["panel_width"] != struct.pack(">I", 1272)
            or panel["panel_height"] != struct.pack(">I", 1696)):
        raise ValueError
    binding = BINDINGS.get(hardware["/mmc@11230000"]["compatible"], "other")
    return dict(status="matched", embedded_storage_binding=binding,
                configuration="conf-mt8113-ao5", fit_bytes=len(raw), kernel_bytes=len(kernel),
                ramdisk_bytes=len(archive["data"]), tree_bytes=len(dtb["data"]))


def inspect(read, size):
    """Read only the FIT span at byte zero of an isolated kernel or p1 image."""
    result = dict(status="unrecognized", authenticity_verified=False, boot_verified=False,
                  firmware_version_verified=False, hardware_ready=False)
    if type(size) is not int or not 56 <= size <= SIZE:
        return result

    def chunk(pos, length):
        try:
            block = read(pos, length)
        except Exception:
            raise ValueError from None
        if type(block) is not bytes or len(block) != length:
            raise ValueError
        return block

    try:
        first = chunk(0, 40)
        magic, total = struct.unpack_from(">II", first)
        if magic != 0xd00dfeed or not 56 <= total <= size or size not in (total, SIZE):
            return result
        data = [first]
        for offset in range(40, total, MAX_READ):
            data.append(chunk(offset, min(MAX_READ, total - offset)))
        result.update(_match(b"".join(data)))
    except (KeyError, ValueError, struct.error):
        pass
    return result
