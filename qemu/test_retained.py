"""Offline retained journal checks using tiny synthetic native shelves."""
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import ram_shelf, retained


INDEX = 4096
HEADER = INDEX + 8192
COUNTS = (2, 3, 4)
EMPTY = bytes(32768)


def volume(title=b"One", clips=0):
    head = b"INKROOM1" + struct.pack("<5H", 1, clips, *COUNTS) + title + b"\0Author\0"
    chapter = struct.pack("<4H", 1, 1, 1, 0) + b"Chapter\0\0"
    pages = [struct.pack("<4H", min(i, 2), min(i, 3), i, 0) + b"Text\0\0"
             for count in COUNTS for i in range(1, count + 1)]
    return [head, chapter] + [chapter] * clips + pages + [bytes(6912)] * 8


def pack(*books):
    bounds = [1]
    for book in books:
        bounds.append(bounds[-1] + len(book))
    head = b"INKSHLF2" + struct.pack(f"<{len(books) + 2}H", len(books), *bounds)
    return ram_shelf.pack([(0, head + bytes(range(len(books))))] +
                          [(0, data) for book in books for data in book])


def change(data, offset, value):
    updated = bytearray(data)
    updated[offset:offset+len(value)] = value
    struct.pack_into("<I", updated, 16, zlib.crc32(memoryview(updated)[INDEX:]))
    return updated


class Retained(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plain = pack(volume(), volume(b"Two", clips=1))
        cls.shelf = retained.prepare(cls.plain)
        cls.one, cls.two, cls.three, cls.four = [
            retained.encode(cls.shelf, 0, gen, page, marks=marks)
            for gen, page, marks in ((1, 1, []), (2, 2, []), (3, 2, [(2, 2, 2)]), (4, 3, [(2, 2, 2)]))]

    def read(self, pair, book=0):
        return retained.inspect(self.shelf, pair.ljust(len(EMPTY), b"\0"))[book]

    def test_preparation(self):
        self.assertEqual((retained.START, retained.SIZE, retained.PAIR), (0x49800000, 32768, 1024))
        self.assertEqual(self.plain, pack(volume(), volume(b"Two", clips=1)))
        self.assertIsInstance(self.shelf, bytes)
        self.assertEqual(len(self.shelf), len(self.plain))
        self.assertEqual(self.shelf[INDEX+128:INDEX+137], b"ZERORAMJ1")
        for addr in (HEADER, HEADER + len(volume()) * 8192):
            self.assertEqual(self.shelf[addr+4096:addr+4104], b"ZEROPAIR")
            self.assertEqual(self.shelf[addr+4136:addr+5160], bytes(1024))
        self.assertEqual(self.shelf[16:20], struct.pack("<I", zlib.crc32(self.shelf[INDEX:])))
        self.assertEqual(self.read(EMPTY)["generation"], 0)
        self.assertIsNone(self.read(EMPTY)["page"])
        self.assertEqual(retained.anchor(self.shelf, 1, 4, size=2), (2, 3, 4))
        self.assertEqual(retained.anchor(self.shelf, 0, 2), (2, 2, 2))
        self.assertEqual(retained.anchor(self.shelf, 0, 1, size=0), (1, 1, 1))

    def test_unique_keys_and_reordering(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            retained.prepare(pack(volume(), volume(clips=1)))
        new = retained.prepare(pack(volume(b"Two"), volume()))
        self.assertEqual(retained.encode(new, 1, 1, 1), self.one)
        with self.assertRaises(ValueError):
            retained.inspect(new, self.one + EMPTY[512:])
        other = retained.encode(self.shelf, 1, 1, 3, dark=True)
        self.assertNotEqual(other[16:48], self.one[16:48])
        self.assertEqual(self.read(other + self.two)["slots"], [None, 2])
        self.assertEqual(retained.encode(new, 0, 1, 3, dark=True), other)
        for i, dark in enumerate((False, True)):
            state = self.read(self.one + self.two + other, i)
            self.assertEqual((state["generation"], state["page"], state["dark"]),
                             (2-i, 2+i, dark))

    def test_bounded_bank(self):
        for bad in (b"", EMPTY[:-1], EMPTY+b"\0", EMPTY[:-1]+b"x", 32768):
            with self.assertRaises(ValueError):
                retained.inspect(self.shelf, bad)
        shelf = retained.prepare(pack(*(volume(str(i).encode()) for i in range(32))))
        marks = [COUNTS] * 48
        last = retained.encode(shelf, 31, 2**64-2, 4, size=2, marks=marks)
        states = retained.inspect(shelf, EMPTY[:-512] + last)
        self.assertEqual([s["generation"] for s in states], [0] * 31 + [2**64-2])
        self.assertEqual(states[-1]["marks"], marks)
        with self.assertRaises(ValueError):
            retained.prepare(pack(*(volume(str(i).encode()) for i in range(33))))

    def test_bad_transport_and_layout(self):
        for bad in (self.plain[:-1], self.shelf, b"", self.plain + b"\0", None,
                    bytes(8192), self.plain[:-1] + b"x", change(self.plain, len(self.plain)-1, b"x")):
            with self.assertRaises(ValueError):
                retained.prepare(bad)
        for offset, data in ((INDEX, b"x"), (INDEX+8, bytes(2)), (INDEX+10, b"\0"),
                             (INDEX+12, b"\1"), (INDEX+14, b"\1"), (INDEX+16, b"\1"),
                             (INDEX+128, b"ZEROACK01"), (HEADER, b"x"),
                             (HEADER+8, b"\0"), (HEADER+12, b"\0"), (HEADER+18, b"\xff"),
                             (HEADER+18, b"\0"), (HEADER+2048, b"INKSAVE1"),
                             (HEADER+3072, b"ZEROKO1"), (HEADER+4096, b"ZEROPAIR")):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                retained.prepare(change(self.plain, offset, data))

    def test_invalid_shelf_binding(self):
        with self.assertRaises(ValueError):
            retained.inspect(self.plain, EMPTY)
        for offset, value in ((INDEX+128, b"ZEROPAIRS"), (HEADER+4104, bytes(32)),
                              (HEADER+4096, b"x"), (HEADER+4136, b"x"),
                              (HEADER+5159, b"x"), (HEADER+8192*2+8, b"x")):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                retained.inspect(change(self.shelf, offset, value), EMPTY)

    def test_first_commit_and_retries(self):
        # A retry erases remaining words in reverse order, leaving only a
        # shorter prefix. Each prefix must be safe to treat as unsaved.
        for cut in range(0, 512, 4):
            with self.subTest(cut=cut):
                self.assertEqual(self.read(self.one[:cut])["generation"], 0)
        self.assertEqual(self.read(self.one)["generation"], 1)

    def test_torn_write_and_last_confirmed_snapshot(self):
        key = self.shelf[HEADER+4104:HEADER+4136]
        raw = struct.pack("<8sQ32sHBBBB3H", b"ZEROJNL1", 3, key, 2, 1, 1, 0, 1, 2, 2, 2)
        body = raw.ljust(508, b"\0")
        self.assertEqual(self.three, body + struct.pack("<I", zlib.crc32(body)))
        self.assertEqual(self.read(self.one + self.two)["slots"], [1, 2])
        torn = bytes(4) + self.four[4:64] + self.two[64:]
        self.assertEqual(self.read(self.three + torn),
                         dict(slots=[3, None], generation=3, page=2, size=1, opened=True,
                              dark=False, saved=1, marks=[(2, 2, 2)]))
        self.assertEqual(self.read(self.three + self.four)["slots"], [3, 4])
        for cut in range(4, 513, 4):
            interrupted = bytes(4) + self.four[4:cut] + self.two[cut:]
            self.assertEqual(self.read(self.three + interrupted)["generation"], 3)

    def test_corrupt_records(self):
        wrong = bytearray(self.three)
        wrong[508] ^= 1
        self.assertEqual(self.read(bytes(wrong) + self.two)["slots"], [None, 2])
        for bad in (wrong, self.two + self.one, self.one + self.four,
                    self.three[:64], bytes(512) + self.two[:64]):
            with self.assertRaises(ValueError):
                self.read(bad)
        for offset, value in ((0, 0), (8, 0), (48, 4), (50, 3), (51, 2),
                              (52, 2), (53, 49), (54, 3), (60, 1)):
            bad = bytearray(self.three)
            bad[offset] = value
            bad[508:] = struct.pack("<I", zlib.crc32(bad[:508]))
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.read(bad)

    def test_encode_and_anchor_reject_invalid_input(self):
        for update in (dict(book=-1), dict(book=2), dict(generation=0), dict(generation=1 << 64),
                       dict(page=4), dict(size=3), dict(dark=2), dict(opened=0),
                       dict(marks=[COUNTS] * 49), dict(marks=[(1, 1)]), dict(marks=[(3, 2, 1)])):
            values = dict(book=0, generation=1, page=1) | update
            with self.subTest(update=update), self.assertRaises(ValueError):
                retained.encode(self.shelf, **values)
        for book, page, size in ((0, 0, 1), (1, 4, 1), (2, 1, 0), (0, 1, 3)):
            with self.assertRaises(ValueError):
                retained.anchor(self.shelf, book, page, size=size)
        for offset in (0, 6):
            data = change(pack(volume()), HEADER+8192*2+offset, b"\xff")
            with self.assertRaises(ValueError):
                retained.anchor(retained.prepare(data), 0, 1, size=0)


if __name__ == "__main__":
    unittest.main()
