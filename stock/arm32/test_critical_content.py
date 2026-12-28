"""Synthetic in-memory checks of PW7 critical partition fill detection."""
import hashlib
import json
import os
from unittest.mock import patch
from . import amaro_reference
import unittest

from .critical_content import Scan


MIB = 1 << 20
P1, P2, P3 = MIB, 14 * MIB, 22 * MIB
P8, P9 = 3227648 * 512, 5849088 * 512
END = 30777344 * 512
EMPTY = dict(p1="missing", p2="missing", p8="missing")


class Content(unittest.TestCase):
    def test_missing_and_unrelated_data(self):
        scan = Scan()
        self.assertEqual(scan.report(), EMPTY)
        scan.feed(0, bytes(P1))
        scan.feed(P3, b"private data")
        scan.feed(P8 - 1, b"x")
        scan.feed(P9, bytes(256))
        scan.feed(END - 1, b"z")
        self.assertEqual(json.loads(json.dumps(scan.report())), EMPTY)

    def test_chunk_across_kernel_and_waveform_boundary(self):
        scan = Scan()
        scan.feed(P1 - 1, b"X" + bytes(MIB))
        before = scan.report()
        scan.feed(P1 + MIB, bytes(12 * MIB) + b"\xff" * 67)
        self.assertEqual(scan.report(), dict(p1="all-00", p2="partial", p8="missing"))
        scan.feed(P2 + 67, b"\xff" * (P3 - P2 - 67) + b"X")
        self.assertEqual(scan.report(), dict(p1="all-00", p2="all-ff", p8="missing"))
        self.assertEqual(before, EMPTY | dict(p1="partial"))

    def test_nonuniform_and_other_uniform_content(self):
        # The only evidence from 'other' is that neither fill pattern matched.
        for first, middle, last in ((0, 0, 255), (255, 0, 0), (0, 255, 255),
                                    (255, 255, 0), (255, 8, 255), (73, 73, 73)):
            with self.subTest(first=first, middle=middle, last=last):
                scan = Scan()
                scan.feed(P2, bytes([first]))
                scan.feed(P2 + 1, bytes([middle]) * (P3 - P2 - 2))
                scan.feed(P3 - 1, bytes([last]))
                self.assertEqual(scan.report(), EMPTY | dict(p2="other"))

    def test_one_byte_exception_inside_read(self):
        scan = Scan()
        scan.feed(P2, b"\xff" * 123 + b"X" + b"\xff" * (P3 - P2 - 124))
        self.assertEqual(scan.report()["p2"], "other")

    def test_one_byte_gaps_stay_partial(self):
        scan = Scan()
        scan.feed(P1 + 1, bytes(P2 - P1 - 1))
        scan.feed(P2, b"X")
        scan.feed(P2 + 2, bytes(P3 - P2 - 2))
        scan.feed(P8, b"\x00\xff")
        self.assertEqual(scan.report(), dict(p1="partial", p2="partial", p8="partial"))

    def test_full_system_with_split_boundaries(self):
        # Reuse one window across all 1,280 MiB, including the 2 GiB boundary.
        scan = Scan()
        block = bytes(8 * MIB)
        for start in range(P8, P9, len(block)):
            scan.feed(start, block)
        self.assertEqual(scan.report(), EMPTY | dict(p8="all-00"))
        self.assertEqual(scan.reference.report()["p8"], "different")

    def test_prefix_ignores_padding_and_never_reports_payload_hash(self):
        data = b"generated fixture"
        digest = hashlib.sha256(data).hexdigest()
        with patch.dict(amaro_reference.INPUTS, {"boot.img": (len(data), digest)}):
            for payload, state in ((data, "matched"), (data[:-1]+b"X", "different")):
                scan = Scan()
                scan.feed(P1-1, b"X"+payload[:3])
                self.assertEqual(scan.reference.report()["p1_prefix"], "partial")
                scan.feed(P1+3, payload[3:]+b"arbitrary suffix")
                result = scan.reference.report()
                self.assertEqual(result["p1_prefix"], state)
                self.assertEqual(result["p8"], "missing")
                self.assertNotIn(digest, json.dumps(result))
                self.assertFalse(result["firmware_version_verified"])
                self.assertFalse(result["hardware_ready"])
            scan = Scan()
            scan.feed(P1+1, data)
            self.assertEqual(scan.reference.report()["p1_prefix"], "partial")

    def test_reference_size_must_fit(self):
        for name, size in [("boot.img", P2-P1+1), ("rootfs.img", P9-P8-1)]:
            with patch.dict(amaro_reference.INPUTS, {name: (size, "a"*64)}), self.assertRaises(ValueError):
                Scan()

    @unittest.skipUnless(os.getenv("ZERO_TEST_STOCK_GEOMETRY") == "1", "local archived inputs")
    def test_distributed_reference_pair(self):
        from qemu import stock_geometry
        scan = Scan()
        root = stock_geometry.SOURCE
        for pos, path in ((P1, root/"boot_images"/"boot.img"), (P8, root/"rootfs.img")):
            self.assertEqual(path.resolve(), path)
            with path.open("rb") as source:
                while data := source.read(2*MIB-512):
                    scan.feed(pos, data)
                    pos += len(data)
        result = scan.reference.report()
        self.assertEqual(result["p1_prefix"], "matched")
        self.assertEqual(result["p8"], "matched")
        self.assertFalse(result["firmware_version_verified"])

    def test_malformed_or_duplicate_ranges(self):
        scan = Scan()
        scan.feed(P2, b"abc")
        for offset, data in ((True, b"x"), (float(P3), b"x"), (-1, b"x"),
                             (P1, b"x"), (P2, b"abc"), (P2 + 2, b"zz"),
                             (P3, b""), (P3, "text"), (P3, bytearray(5)),
                             (END - 1, b"xx"), (END, b"x")):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                scan.feed(offset, data)
        scan.feed(P2 + 3, bytes(P3 - P2 - 3))
        self.assertEqual(scan.report(), EMPTY | dict(p2="other"))


if __name__ == "__main__":
    unittest.main()
