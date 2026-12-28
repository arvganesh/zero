"""Synthetic metadata only. No disk image, device path or partition payload."""
import json
import struct
import unittest

from stock.arm32 import gpt, layout
from qemu.storage_fixture import (ALTERNATE, DISK, ENTRIES, MIRROR, PRIMARY, REGIONS,
                                  _checksum, make_metadata, mutated_entries, replace)


class Gpt(unittest.TestCase):
    def check(self, regions):
        calls = []

        def read_at(offset, size):
            calls.append((offset, size))
            return regions[offset]

        try:
            return gpt.validate(read_at)
        finally:
            # A redirected metadata pointer must never trigger an extra read.
            self.assertEqual(calls, list(REGIONS.items())[:len(calls)])

    def test_exact_read_set_and_redaction(self):
        regions = make_metadata()
        self.assertEqual({pos: len(data) for pos, data in regions.items()}, REGIONS)
        calls = []

        def read_at(offset, size):
            calls.append((offset, size))
            return regions[offset]

        result = gpt.validate(read_at)
        self.assertEqual(calls, list(REGIONS.items()))
        self.assertEqual(result, dict(profile="GPT 1.0 128x128", partition_count=10,
                                      sector_bytes=512, metadata_bytes=34304, mirror_match=True,
                                      hardware_profile_confirmed=False, hardware_ready=False))
        self.assertNotRegex(json.dumps(result), "fixture|synthetic|kernel|userdata")

    def test_protective_mbr_excludes_hybrids(self):
        for offset in (440, 444, 446, 448, 450, 451, 454, 458, 462, 478, 509, 510, 511):
            regions = make_metadata()
            mbr = regions[0]
            regions[0] = replace(mbr, offset, bytes([mbr[offset] ^ 1]))
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.check(regions)

    def test_bad_reads_and_private_exceptions(self):
        for pos, size in REGIONS.items():
            for value in (None, bytearray(size), bytes(size + 1), bytes(size - 1)):
                with self.subTest(pos=pos), self.assertRaises(ValueError):
                    self.check({**make_metadata(), pos: value})

        def error(offset, size):
            raise OSError("private-fixture-path")

        with self.assertRaises(ValueError) as rejected:
            gpt.validate(error)
        self.assertNotIn("private", str(rejected.exception))

    def test_each_checksum_and_header_geometry(self):
        for pos, array in ((PRIMARY, ENTRIES), (ALTERNATE, MIRROR)):
            for key, offset in ((pos, 16), (pos, 88), (array, 400), (array, 16383)):
                regions = make_metadata()
                original = regions[key]
                regions[key] = replace(original, offset, bytes([original[offset] ^ 1]))
                with self.subTest(key=key, offset=offset), self.assertRaises(ValueError):
                    self.check(regions)
            for offset in (0, 8, 12, 20, 24, 32, 40, 48, 56, 72, 80, 84, 92, 511):
                regions = make_metadata()
                original = regions[pos]
                changed = replace(original, offset, bytes([original[offset] ^ 1]))
                regions[pos] = _checksum(changed, regions[array])
                with self.subTest(pos=pos, offset=offset), self.assertRaises(ValueError):
                    self.check(regions)

    def test_consistent_but_unexpected_partition_arrays(self):
        for offset, value in [
            (0, bytes(16)), (16, bytes(16)), (16, DISK),
            (128 + 16, (1).to_bytes(16, "little")),
            (32, struct.pack("<Q", 2049)), (40, struct.pack("<Q", 28672)),
            (40, bytes(8)), (9 * 128 + 40, struct.pack("<Q", layout.CAPACITY - 33)),
            (48, struct.pack("<Q", 1 << 47)), (56, "private".encode("utf-16-le")),
            (56, b"\x00\xd8"), (127, b"X"), (1280, b"X"), (16383, b"X"),
        ]:
            with self.subTest(offset=offset), self.assertRaises(ValueError) as rejected:
                self.check(mutated_entries(offset, value))
            self.assertNotIn("private", str(rejected.exception))
        regions = make_metadata()
        for header in (PRIMARY, ALTERNATE):
            regions[header] = _checksum(replace(regions[header], 56, bytes(16)), regions[ENTRIES])
        with self.assertRaises(ValueError):
            self.check(regions)

    def test_individually_valid_copies_must_agree(self):
        # A type-specific attribute is opaque, and either metadata pair is
        # internally valid. A primary and alternate from different pairs fail.
        variant = mutated_entries(48, struct.pack("<Q", 1 << 60))
        self.assertTrue(self.check(variant)["mirror_match"])
        regions = make_metadata()
        regions[MIRROR], regions[ALTERNATE] = variant[MIRROR], variant[ALTERNATE]
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.check(regions)


if __name__ == "__main__":
    unittest.main()
