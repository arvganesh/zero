"""Static checks for the high reader's simulation-only RAM restore slots."""
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import native_image, ram_shelf, slot_map
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS, records
from qemu.test_ram_map import IOMEM


def reserved(addr, length=1, *, node=False):
    if node:
        child = f"private-test {{ reg = <0 {addr:#x} 0 {length:#x}>; }};"
        return compile_tree(DTS.replace("ranges;", "ranges; " + child, 1))
    row = f"/memreserve/ {addr:#x} {length:#x};"
    return compile_tree(DTS.replace("/dts-v1/;", "/dts-v1/;\n" + row))


def named(addr, length=1):
    row = f"  {addr:08x}-{addr+length-1:08x} : private-test\n"
    return IOMEM.replace("5f400000-", row + "5f400000-")


class Slots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        cls.low = amaro.compile_micro("ram-shelf", atlas=atlas, offline=True)
        cls.reader = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
        cls.shelf = ram_shelf.pack(records())
        cls.tree = compile_tree(DTS)

    def prepare(self, **overrides):
        data = dict(tree=self.tree, iomem=IOMEM, shelf=self.shelf, image=self.reader)
        return slot_map.prepare(**(data | overrides))

    def test_raw_loads_and_zero_fill(self):
        raw = self.prepare()
        self.assertIs(type(raw), bytes)
        self.assertEqual(len(raw), 3 << 20)
        self.assertEqual((slot_map.SCRATCH, slot_map.ACTIVE, slot_map.FALLBACK, slot_map.CANDIDATE),
                         (0x45800000, 0x46000000, 0x49000000, 0x49400000))
        previous = 0
        for seg in native_image.audit(self.reader, ram_shelf=True, high=True)["segments"]:
            start = seg["start"] - 0x46000000
            length, source = seg["file_size"], seg["offset"]
            self.assertFalse(any(raw[previous:start]))
            self.assertTrue(raw[start:start+length] == self.reader[source:source+length])
            previous = start + length
        self.assertFalse(any(raw[previous:]))

    def test_conflicts_including_last_byte(self):
        for start, length in ((0x45800000, 0x20000), (0x49000000, 3 << 20), (0x49400000, 3 << 20),
                              (0x49800000, 0x8000)):
            for addr, size in ((start, 1), (start + length - 1, 1), (start - 1, 2)):
                for kwargs in (dict(iomem=named(addr, size)), dict(tree=reserved(addr, size)),
                               dict(tree=reserved(addr, size, node=True))):
                    with self.subTest(at=hex(addr), source=next(iter(kwargs))):
                        with self.assertRaises(ValueError) as err:
                            self.prepare(**kwargs)
                        self.assertNotIn("private-test", str(err.exception))

    def test_adjacent_ranges_and_gap_allowed(self):
        for addr, length in ((0x457fffff, 1), (0x45820000, 1), (0x49300000, 1 << 20), (0x49700000, 1)):
            with self.subTest(at=hex(addr)):
                self.assertEqual(len(self.prepare(tree=reserved(addr, length), iomem=named(addr, length))),
                                 3 << 20)

    def test_high_reader_and_saved_map_required(self):
        for image in (self.low, self.reader[:-1], self.reader.replace(b"ZERO-HIGH-RAM", bytes(13))):
            with self.assertRaises(ValueError):
                self.prepare(image=image)
        for bad in (None, "", IOMEM[:-5], IOMEM.replace("40008000", "40008001"),
                    IOMEM.replace("Kernel data", "masked")):
            with self.assertRaises(ValueError):
                self.prepare(iomem=bad)
        with self.assertRaises(ValueError):
            self.prepare(tree=compile_tree(DTS.replace("1 11 0xf08", "1 12 0xf08")))
        for addr in (0x46008000, 0x47dfffff, 0x48ffffff):
            with self.assertRaises(ValueError):
                self.prepare(tree=reserved(addr))

    def test_reject_bad_shelves(self):
        for index in (0, 8, 12, 16, 20, 4095, 4096):
            bad = bytearray(self.shelf)
            bad[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.prepare(shelf=bad)
        for last in (4096 + 8191, -1):
            bad = bytearray(self.shelf)
            bad[last] ^= 1
            struct.pack_into("<I", bad, 16, zlib.crc32(memoryview(bad)[4096:]))
            with self.assertRaisesRegex(ValueError, "terminator"):
                self.prepare(shelf=bad)
        for bad in (self.shelf[:-1], self.shelf + bytes(8192), self.shelf[:4096],
                    bytes(ram_shelf.CAPACITY + 1)):
            with self.assertRaises(ValueError):
                self.prepare(shelf=bad)

    def test_full_shelf(self):
        shelf = ram_shelf.pack([(0, b"record")] * ram_shelf.MAX_RECORDS)
        self.assertEqual(len(self.prepare(shelf=shelf)), 3 << 20)

    def test_saved_capture_if_available(self):
        dtb, resources = amaro.LIVE_DTB, amaro.LIVE_DTB.with_name("iomem.txt")
        if not dtb.is_file() or not resources.is_file():
            self.skipTest("Private saved capture unavailable")
        raw = self.prepare(tree=dtb.read_bytes(), iomem=resources.read_text())
        self.assertTrue(raw == self.prepare())


if __name__ == "__main__":
    unittest.main()
