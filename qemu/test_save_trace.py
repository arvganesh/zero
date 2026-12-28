"""Generated two-device event streams. No emulator, disks or saved captures."""
import unittest

from . import cold_trial, save_trace
from .test_guest_trace import CARD, LINUX, RESET
from .test_stock_geometry import SETUP, BOOT
from .test_warm_trace import START, STOP, FRAME, TOUCH
from .test_watch_trace import EXPIRED


BASE = 0x110ff000
IDENTITY = bytes(range(32))
EMPTY = bytes(512)
INITIAL = (b"ZERONVM1" + IDENTITY).ljust(512, b"\0") + EMPTY * 64


def reg(offset, value, write=False):
    op = "write" if write else "read"
    return (f"memory_region_ops_{op} cpu 0 mr 0xd addr {BASE+offset:#x} "
            f"value {value:#x} size 4 name 'amaro-journal'\n").encode()


def block(offset, length=512, write=False):
    op = "pwritev" if write else "preadv"
    return f"blk_co_{op} blk 0x3 bs 0x4 offset {offset} bytes {length} flags 0x0\n".encode()


def words(offset, data, write=False):
    return b"".join(reg(offset + i, int.from_bytes(data[i:i+4], "little"), write)
                    for i in range(0, len(data), 4))


def pair(data=EMPTY, other=EMPTY, index=0):
    out = reg(0, 0x314d564e) + words(32, IDENTITY)
    for i, payload in enumerate((data, other), index):
        out += reg(4, i, True) + reg(4, i) + reg(8, 1, True)
        out += block((i+1)*512) + reg(12, 1) + words(512, payload)
    return out


def write(index, data, cut=False):
    return (reg(4, index, True) + reg(4, index) + words(512, data, True)
            + reg(8, 2, True) + block((index+1)*512, 64 if cut else 512, True)
            + reg(12, 2 if cut else 1))


def sector(gen):
    return b"ZEROJNL1" + gen.to_bytes(8, "little") + bytes([gen]) * 496


def trace(events, *, reset=EXPIRED, linux=LINUX):
    return SETUP + block(0) + START + TOUCH * 3 + FRAME + events + reset + linux + STOP


ONE, TWO, THREE, FOUR = map(sector, (1, 2, 3, 4))
INPUT = INITIAL[:512] + THREE + TWO + INITIAL[1536:]
FIRST = pair() + pair() + write(0, ONE) + pair(ONE)
CUT = pair(THREE, TWO) * 2 + write(1, FOUR, True)
RAW = trace(FIRST)
PLAN = dict(watchdog=True, ops=cold_trial._ops(1, [1], None), initial=INITIAL, writes=[ONE])


class SaveTrace(unittest.TestCase):
    def test_three_writes_then_watchdog(self):
        stream = (pair() + pair(index=2) + pair() + write(0, ONE) + pair(ONE) * 2
                  + write(1, TWO) + pair(ONE, TWO) * 2 + write(0, THREE) + pair(THREE, TWO))
        io, boot = save_trace.validate(trace(stream), 1, watchdog=True,
                                       ops=cold_trial._ops(2, [1, 2, 3], None),
                                       initial=INITIAL, writes=[ONE, TWO, THREE])
        self.assertEqual((io["journal_header_reads"], io["journal_reads"], io["journal_writes"]),
                         (1, 16, 3))
        self.assertFalse(io["journal_torn"])
        self.assertEqual(io["journal_write_bytes"], 1536)
        self.assertEqual((io["guest_block_reads"], io["guest_block_writes"], io["msdc_mmio"]), (0, 0, 0))
        self.assertEqual(boot["overlay_write_partitions"], [10])

    def test_cut_then_restart_and_recovery(self):
        plan = dict(watchdog=True, ops=cold_trial._ops(1, [4], "cut"), initial=INPUT, writes=[FOUR])
        io, _ = save_trace.validate(trace(CUT), 1, **plan)
        self.assertEqual((io["journal_reads"], io["journal_writes"], io["journal_write_bytes"]), (4, 1, 64))
        self.assertTrue(io["journal_torn"])
        for end in (write(1, FOUR), write(1, FOUR, True).replace(reg(12, 2), reg(12, 1)),
                    write(1, FOUR, True).replace(block(1024, 64, True), block(1024, 512, True)),
                    write(1, FOUR, True) + pair(THREE, FOUR)):
            with self.assertRaises(RuntimeError):
                save_trace.validate(trace(pair(THREE, TWO)*2 + end), 1, **plan)
        torn = FOUR[:64] + TWO[64:]
        image = INPUT[:1024] + torn + INPUT[1536:]
        io, _ = save_trace.validate(trace(pair(THREE, torn), reset=RESET), 1, watchdog=False,
                                    ops=cold_trial._ops(1, [], None), initial=image, writes=[])
        self.assertEqual(io["journal_reads"], 2)
        self.assertEqual(io["journal_writes"], 0)

    def test_exact_journal_commands_only(self):
        for event in (reg(0, 0x314d564e), reg(32, 0x03020100), reg(4, 0, True), reg(4, 1),
                      reg(8, 1, True), reg(12, 1), reg(0x3fc, 0), reg(0x3fc, 0x01010101, True),
                      block(0), block(512), block(1024), reg(8, 2, True), block(512, 512, True)):
            self.assertIn(event, RAW)
            for replacement in (b"", event * 2):
                with self.subTest(event=event[:60]), self.assertRaises(RuntimeError):
                    save_trace.validate(RAW.replace(event, replacement, 1), 1, **PLAN)

    def test_only_exact_read_sign_extension(self):
        for word in (0x80000000, 0xffffffff):
            sector_data = ONE[:-4] + word.to_bytes(4, "little")
            raw = trace(pair() * 2 + write(0, sector_data) + pair(sector_data))
            plan = PLAN | dict(writes=[sector_data])
            signed = word | 0xffffffff00000000
            low = reg(0x3fc, word)
            good = raw.replace(low, reg(0x3fc, signed))
            self.assertEqual(save_trace.validate(good, 1, **plan)[0]["journal_writes"], 1)
            for bad in (raw.replace(low, reg(0x3fc, word | 1 << 32)),
                        raw.replace(low, reg(0x3fc, signed | 1 << 64)),
                        raw.replace(reg(12, 1), reg(12, 0xffffffff00000001)),
                        raw.replace(reg(0x3fc, word, True), reg(0x3fc, signed, True))):
                with self.assertRaises(RuntimeError):
                    save_trace.validate(bad, 1, **plan)

    def test_reject_substitution_and_bad_status(self):
        for original, replacement in (
                (b"cpu 0 mr 0xd", b"cpu 1 mr 0xd"), (b"mr 0xd", b"mr 0xe"),
                (b"size 4 name 'amaro-journal'", b"size 2 name 'amaro-journal'"),
                (b"amaro-journal", b"serial"), (reg(4, 1), reg(4, 0)),
                (reg(0, 0x314d564e), reg(0, 0)), (reg(32, 0x03020100), reg(32, 0)),
                (reg(12, 1), reg(12, 2)), (reg(8, 2, True), reg(8, 1, True)),
                (block(512), block(1024)), (block(512), block(512, 64)),
                (block(512), block(512, 512, True)), (block(512), BOOT),
                (block(512), block(512).replace(b"blk 0x3", b"blk 0x2")),
                (block(512), block(512).replace(b"bs 0x4", b"bs 0x5")),
                (reg(8, 1, True) + block(512), block(512) + reg(8, 1, True)),
                (reg(0x3fc, 0x01010101), reg(0x3fc, 0)),
                (reg(0x3fc, 0x01010101, True), reg(0x3fc, 0, True))):
            self.assertIn(original, RAW)
            with self.subTest(original=original[:48]), self.assertRaises(RuntimeError):
                save_trace.validate(RAW.replace(original, replacement, 1), 1, **PLAN)

    def test_preserve_storage_and_reset_boundaries(self):
        for event in (reg(0, 0x314d564e), reg(0, 0).replace(b"amaro-journal", b"other"),
                      reg(4096, 0), reg(-1, 0).replace(b"amaro-journal", b"other"),
                      block(0), block(512, 512, True), EXPIRED, RESET, START):
            for raw in (trace(FIRST + event), trace(FIRST, linux=event + LINUX)):
                with self.assertRaises(RuntimeError):
                    save_trace.validate(raw, 1, **PLAN)
        for linux in (LINUX.replace(b"blk 0x1", b"blk 0x03"), LINUX.replace(b"bs 0x5", b"bs 0x04"),
                      LINUX.replace(b"blk 0x1", b"blk 0x3").replace(b"flags 0x0", b"flags 0x1")):
            with self.assertRaises(RuntimeError):
                save_trace.validate(trace(FIRST, linux=linux), 1, **PLAN)
        for raw in (trace(CARD + FIRST), trace(FIRST, reset=RESET),
                    trace(FIRST, linux=BOOT), RAW[:-1], RAW.replace(FRAME, b"")):
            with self.assertRaises(RuntimeError):
                save_trace.validate(raw, 1, **PLAN)

    def test_invalid_plans(self):
        for bad in (dict(ops=[]), dict(initial=INITIAL[:-1]), dict(initial=bytes(len(INITIAL))),
                    dict(writes=[ONE[:-1]]), dict(writes=[TWO]), dict(watchdog=1),
                    dict(ops=[(False, 1), (1, 1)], writes=[]), dict(ops=PLAN["ops"][:-1])):
            with self.assertRaises(ValueError):
                save_trace.validate(RAW, 1, **(PLAN | bad))


if __name__ == "__main__":
    unittest.main()
