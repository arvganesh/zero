"""Offline check of one proposed standard GPT profile against saved PW7 geometry.

The capture records partition names and sector extents. It does not establish
that hardware uses these GPT structures. CRCs only check internal consistency.
The caller owns an already-open, stable regular file of exactly CAPACITY sectors.
"""
from collections.abc import Callable
import struct
import zlib

from . import layout


_SECTOR = layout.SECTOR
_LAST = layout.CAPACITY - 1
_COUNT, _WIDTH = 128, 128
_ARRAY_SIZE = _COUNT * _WIDTH
_BACKUP = _LAST - _ARRAY_SIZE // _SECTOR
_FIRST_USABLE = 2 + _ARRAY_SIZE // _SECTOR
_HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
_ENTRY = struct.Struct("<16s16sQQQ72s")


def _read(read_at, sector, count):
    # No location or length supplied by the image controls a read.
    try:
        raw = read_at(sector * _SECTOR, count)
    except Exception:
        # The callback may include a private path or data in its error text.
        raise ValueError("Cannot read GPT metadata") from None
    if type(raw) is not bytes or len(raw) != count:
        raise ValueError("Expected an exact GPT metadata read")
    return raw


def _protective_mbr(raw):
    # Only one non-bootable protective entry. This profile's capacity exceeds
    # legacy CHS addressing, so its final CHS field is saturated.
    entry = b"\x00\x00\x02\x00\xee\xff\xff\xff" + struct.pack("<II", 1, _LAST)
    if raw[440:] != bytes(6) + entry + bytes(48) + b"\x55\xaa":
        raise ValueError("Expected the standard protective MBR profile")


def _header(raw, primary):
    (signature, revision, size, checksum, reserved, current, alternate, first,
     last, disk, table, count, width, array_crc) = _HEADER.unpack_from(raw)
    positions = (1, _LAST, 2) if primary else (_LAST, 1, _BACKUP)
    if (signature != b"EFI PART" or revision != 0x10000 or size != _HEADER.size
            or reserved or any(raw[_HEADER.size:]) or not any(disk)
            or (current, alternate, table) != positions
            or (first, last) != (_FIRST_USABLE, _BACKUP - 1)
            or (count, width) != (_COUNT, _WIDTH)):
        raise ValueError("Unexpected GPT header or geometry")
    if zlib.crc32(raw[:16] + bytes(4) + raw[20:_HEADER.size]) != checksum:
        raise ValueError("Invalid GPT header checksum")
    return disk, array_crc


def _partitions(raw, disk):
    # Partition types can repeat. Disk and unique partition identifiers cannot.
    identities = {disk}
    for index, (start, end, label) in enumerate(layout.CAPTURE):
        kind, identity, first, last, attrs, name = _ENTRY.unpack_from(raw, index * _WIDTH)
        if not any(kind) or not any(identity) or identity in identities:
            raise ValueError("Missing or duplicate GPT identifier")
        identities.add(identity)
        # Bit positions 3..47 are reserved. Leave the three defined flags
        # and the type-specific high bits opaque, but compare both copies.
        if attrs & 0x0000FFFFFFFFFFF8:
            raise ValueError("Reserved GPT attribute bits set")
        if (not _FIRST_USABLE <= first <= last < _BACKUP
                or (first, last + 1) != (start, end)
                or name != label.encode("utf-16-le").ljust(72, b"\0")):
            raise ValueError("Unexpected PW7 GPT partition geometry or label")
    if any(raw[len(layout.CAPTURE) * _WIDTH:]):
        raise ValueError("Unexpected data in unused GPT entries")


def validate(read_at: Callable[[int, int], bytes]) -> dict:
    """Read five fixed metadata regions using absolute byte offsets and counts.

    An exact file-size and regular-file check must precede this call. No
    partition payload, boot area or sector outside the five regions is read.
    """
    _protective_mbr(_read(read_at, 0, _SECTOR))
    primary = _header(_read(read_at, 1, _SECTOR), True)
    entries = _read(read_at, 2, _ARRAY_SIZE)
    mirror = _read(read_at, _BACKUP, _ARRAY_SIZE)
    backup = _header(_read(read_at, _LAST, _SECTOR), False)
    if zlib.crc32(entries) != primary[1] or zlib.crc32(mirror) != backup[1]:
        raise ValueError("Invalid GPT entry array checksum")
    if primary != backup or entries != mirror:
        raise ValueError("GPT copies disagree")
    _partitions(entries, primary[0])
    return dict(profile="GPT 1.0 128x128", partition_count=len(layout.CAPTURE),
                sector_bytes=_SECTOR, metadata_bytes=3 * _SECTOR + 2 * _ARRAY_SIZE,
                mirror_match=True, hardware_profile_confirmed=False, hardware_ready=False)
