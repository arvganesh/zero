"""Assemble the volatile input for the Bellatrix4 ARM32 dispatch trial.

The loader has fixed destinations and an independent copy of the header.
Checksums cover the bytes it transfers and detect accidental corruption.
The entire input stays in the simulator's RAM.
"""
import struct
import zlib

from . import irq_map, native_image, ram_map, retained, return_map

LOADER = 0x45800000
BASE, SIZE = 0x4C000000, 0x1400000
ACTIVE = 0x46000000
TREE_OFFSET, KERNEL_OFFSET, SHELF_OFFSET = 0x80000, 0x100000, 0x400000
KERNEL_SIZE = SHELF_OFFSET - KERNEL_OFFSET


def _audit(image, tree, iomem, shelf):
    # The ordinary shelf has no external or retained journal.
    # This also checks the transport length, CRC and record terminators.
    retained._layout(shelf, False)
    irq_map.validate(tree)
    loader = return_map.validate(tree, iomem, LOADER)
    return_map._linux(iomem, BASE, BASE + SIZE)
    layout = ram_map.validate(tree, image, len(shelf), iomem=iomem, high=True,
                              bellatrix=True, stock_return=True, boot_watch=True)
    if (loader["end"] != 0x45820000 or layout["segments"][0]["start"] != 0x46008000
            or layout["work"][-1]["end"] != 0x47E00000):
        raise ValueError("Unexpected dispatch layout")
    # Include unused padding in both input and target windows. Compare the
    # full DTB slot even when the captured tree exceeds its own reservation.
    windows = [(LOADER, loader["end"], "loader"), (BASE, BASE + SIZE, "source"),
               (ACTIVE, layout["work"][-1]["end"], "reader"),
               (ram_map.DTB, ram_map.DTB_LIMIT, "tree"),
               (layout["shelf"]["start"], layout["shelf"]["end"], "shelf"),
               (layout["retained"]["start"], layout["retained"]["end"], "progress")]
    windows.extend((r["start"], r["end"], "reserved") for r in layout["reservations"])
    ram_map._disjoint(windows)
    return layout


def pack(inputs) -> bytes:
    """Recheck a sim-boot-watch reader tuple before constructing its RAM input."""
    if type(inputs) is not tuple or len(inputs) != 5:
        raise ValueError("Expected reader layout, ELF, tree, saved resources and shelf")
    supplied, image, tree, iomem, shelf = inputs
    for data, limit in ((image, native_image.MAX_BYTES), (tree, KERNEL_OFFSET - TREE_OFFSET),
                        (shelf, SIZE - SHELF_OFFSET)):
        if type(data) not in (bytes, bytearray) or not 0 < len(data) <= limit:
            raise ValueError("Expected bounded dispatch data")
    image, tree, shelf = bytes(image), bytes(tree), bytes(shelf)
    try:
        layout = _audit(image, tree, iomem, shelf)
    except (ValueError, struct.error):
        # Shared parser errors may contain private tree labels.
        raise ValueError("Invalid dispatch inputs or conflicting AO5 layout") from None
    if type(supplied) is not dict or supplied != layout:
        raise ValueError("Dispatch layout does not match the audited inputs")

    raw = bytearray(SIZE)
    kernel = memoryview(raw)[KERNEL_OFFSET:SHELF_OFFSET]
    # Ignore ELF headers and non-loadable sections. Leave BSS, all linker
    # gaps, the fault area and the 32 KiB below the ARM entry zero-filled.
    for segment in layout["segments"]:
        start = segment["start"] - ACTIVE
        offset, length = segment["offset"], segment["file_size"]
        if not 0x8000 <= start <= start + length <= segment["end"] - ACTIVE <= KERNEL_SIZE:
            raise ValueError("ARM32 load outside dispatch window")
        kernel[start:start + length] = image[offset:offset + length]
    raw[TREE_OFFSET:TREE_OFFSET + len(tree)] = tree
    raw[SHELF_OFFSET:SHELF_OFFSET + len(shelf)] = shelf
    struct.pack_into("<8I", raw, 0, 0x314D525A, 1, KERNEL_SIZE, len(tree), len(shelf),
                     zlib.crc32(kernel), zlib.crc32(tree), zlib.crc32(shelf))
    return bytes(raw)
