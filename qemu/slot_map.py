"""Validate two source images' RAM windows for the QEMU-only AO5 selector.

This checks the simulated layout against saved static resources. Neither a
free page nor a recovery path on a physical board can be inferred from it.
"""
import struct
import zlib

from . import irq_map, native_image, ram_map, ram_shelf, return_map

SCRATCH = 0x45800000
ACTIVE = 0x46000000
FALLBACK = 0x49000000
CANDIDATE = 0x49400000
SIZE = 3 << 20
_HEADER = struct.Struct("<8sIII")


def _check_shelf(shelf):
    # Mirror the transport checks in src/bin/ram_shelf.rs. The caller passes
    # the packed shelf, before padding the rest of its 16 MiB RAM slot.
    if len(shelf) <= ram_shelf.HEADER:
        raise ValueError("Missing RAM shelf records")
    magic, count, length, crc = _HEADER.unpack_from(shelf)
    body = memoryview(shelf)[ram_shelf.HEADER:]
    if (magic != ram_shelf.MAGIC or not 1 <= count <= ram_shelf.MAX_RECORDS
            or length != count * ram_shelf.PAGE or length != len(body)
            or any(shelf[_HEADER.size:ram_shelf.HEADER])):
        raise ValueError("Invalid RAM shelf header or length")
    if zlib.crc32(body) != crc:
        raise ValueError("Invalid RAM shelf checksum")
    if any(last != 0x0C for last in body[ram_shelf.PAGE-1::ram_shelf.PAGE]):
        raise ValueError("Missing RAM shelf record terminator")


def prepare(tree: bytes, iomem: str, shelf: bytes, image: bytes, *, store=False, read_only=False) -> bytes:
    """Return one audited, zero-filled 3 MiB high reader for either RAM slot."""
    for data, limit in ((tree, ram_map.DTB_LIMIT - ram_map.DTB),
                        (shelf, ram_shelf.CAPACITY), (image, native_image.MAX_BYTES)):
        if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= limit:
            raise ValueError("Expected bounded DTB, packed shelf and ARM32 ELF bytes")
    tree, shelf, image = bytes(tree), bytes(shelf), bytes(image)
    _check_shelf(shelf)
    if read_only:
        from . import frozen_shelf
        if store:
            raise ValueError("Read-only snapshots cannot use a journal device")
        frozen_shelf.inspect(shelf)
    elif shelf[ram_shelf.HEADER+128:ram_shelf.HEADER+137] == b"ZEROVIEW1":
        raise ValueError("Read-only snapshot requires its own reader")
    elif store:
        from . import cold_store
        cold_store.as_retained(shelf)
    elif shelf[ram_shelf.HEADER+128:ram_shelf.HEADER+137] == b"ZERONVM01":
        raise ValueError("Simulated journal shelf requires a matching reader")
    scratch = return_map.validate(tree, iomem, SCRATCH)
    irq_map.validate(tree)
    # ram_map audits the actual ELF via native_image.audit(high=True,
    # ram_shelf=True), including the entry, marker, BSS and permissions.
    try:
        layout = ram_map.validate(tree, image, len(shelf), iomem=iomem, high=True, store=store, read_only=read_only)
    except (ValueError, struct.error):
        # Never include raw DTB node names from the supplied map.
        raise ValueError("Invalid high RAM reader or conflicting AO5 layout") from None
    segments = layout["segments"]
    if (scratch["end"] != 0x45820000 or segments[0]["start"] != 0x46008000
            or layout["work"][-1]["end"] != 0x47E00000):
        raise ValueError("Unexpected AO5 reset ROM layout")
    windows = [(SCRATCH, scratch["end"], "ROM scratch"),
               (ACTIVE, layout["work"][-1]["end"], "active reader"),
               (layout["retained"]["start"], layout["retained"]["end"], "progress"),
               (ram_map.DTB, ram_map.DTB_LIMIT, "DTB"),
               (ram_map.SHELF_START, ram_map.SHELF_START + ram_map.SHELF_SIZE, "shelf")]
    for base, name in ((FALLBACK, "fallback"), (CANDIDATE, "candidate")):
        return_map._linux(iomem, base, base + SIZE)
        windows.append((base, base + SIZE, name))
    windows.extend((r["start"], r["end"], "reserved") for r in layout["reservations"])
    ram_map._disjoint(windows)

    # Include every linker gap, BSS byte and the unused fault area in the
    # same fixed-length checksum domain. Never copy an ELF header or trailer.
    raw = bytearray(SIZE)
    for seg in segments:
        start = seg["start"] - ACTIVE
        length, offset = seg["file_size"], seg["offset"]
        if not 0 <= start <= start + length <= seg["end"] - ACTIVE <= SIZE:
            raise ValueError("ARM32 load outside destination")
        raw[start:start+length] = image[offset:offset+length]
    return bytes(raw)
