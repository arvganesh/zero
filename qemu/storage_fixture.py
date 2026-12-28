"""Synthetic PW7 disk metadata and CRC-correct mutations for QEMU only."""
import struct
import zlib

from stock.arm32 import layout


PRIMARY = 512
ENTRIES = 1024
ALTERNATE = (layout.CAPACITY - 1) * 512
MIRROR = ALTERNATE - 16384
REGIONS = {0: 512, PRIMARY: 512, ENTRIES: 16384, MIRROR: 16384, ALTERNATE: 512}
DISK = b"fixture-disk-id!"


def _checksum(header, entries):
    header = bytearray(header)
    struct.pack_into("<I", header, 88, zlib.crc32(entries))
    struct.pack_into("<I", header, 16, 0)
    struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
    return bytes(header)


def make_metadata() -> dict[int, bytes]:
    """Five synthetic regions keyed by absolute byte position in a PW7-size file."""
    mbr = bytearray(512)
    mbr[446:454] = bytes.fromhex("00 00 02 00 ee ff ff ff")
    struct.pack_into("<II", mbr, 454, 1, layout.CAPACITY - 1)
    mbr[510:] = b"\x55\xaa"
    entries = bytearray(16384)
    for index, (start, end, label) in enumerate(layout.CAPTURE):
        offset = index * 128
        entries[offset:offset + 16] = b"synthetic-type!!"
        entries[offset + 16:offset + 32] = (index + 1).to_bytes(16, "little")
        struct.pack_into("<QQ", entries, offset + 32, start, end - 1)
        name = label.encode("utf-16-le")
        entries[offset + 56:offset + 56 + len(name)] = name

    def header(current, alternate, table):
        block = bytearray(512)
        block[:8] = b"EFI PART"
        struct.pack_into("<II", block, 8, 0x10000, 92)
        struct.pack_into("<4Q", block, 24, current, alternate, 34, layout.CAPACITY - 34)
        block[56:72] = DISK
        struct.pack_into("<QII", block, 72, table, 128, 128)
        return _checksum(block, entries)

    last = layout.CAPACITY - 1
    return {0: bytes(mbr), PRIMARY: header(1, last, 2), ENTRIES: bytes(entries),
            MIRROR: bytes(entries), ALTERNATE: header(last, 1, last - 32)}


def replace(data, offset, payload):
    return data[:offset] + payload + data[offset + len(payload):]


def mutated_entries(offset, value):
    regions = make_metadata()
    for key, header in ((ENTRIES, PRIMARY), (MIRROR, ALTERNATE)):
        regions[key] = replace(regions[key], offset, value)
        regions[header] = _checksum(regions[header], regions[key])
    return regions
