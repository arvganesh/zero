"""Generated traces only. No images, virtual machines or devices."""
import unittest
from unittest.mock import patch

from . import remount_trace as trial, user_fixture, warm_trace
from .test_guest_trace import CARD, RESET, SMC
from .test_stock_geometry import BOOT, ENTRY, HEADER, SETUP, SYSTEM, UPDATE, io
from .test_warm_trace import FRAME, READY, RESET as HOST_RESET, START, STOP, TOUCH


FRAMES = 14
ZERO = TOUCH * 4 + FRAME * FRAMES
LINUX = BOOT + ENTRY + SYSTEM + HEADER + UPDATE
BOUNDARY = STOP + HOST_RESET + READY + START
BASE = user_fixture.FS_START
LIMIT = BASE + user_fixture.BLOCK * user_fixture.BLOCKS


def trace(first=LINUX, second=LINUX, *, boundary=BOUNDARY):
    return SETUP + START + ZERO + RESET + first + boundary + second + STOP


class RemountTrace(unittest.TestCase):
    def reject_phase(self, phase):
        for boot in ("first", "second"):
            with self.subTest(boot=boot), self.assertRaises(RuntimeError):
                trial.validate(trace(**{boot: phase}), FRAMES)

    def test_same_card_two_mounts(self):
        first = CARD + SMC + LINUX + io(BASE, write=True)
        second = SMC + LINUX + UPDATE + io(LIMIT - 512, write=True)
        result = trial.validate(trace(first, second), FRAMES)
        self.assertEqual(result["io"]["snapshot_setup_writes"], 2)
        self.assertEqual(result["io"]["guest_block_writes"], 0)
        self.assertEqual(result["first"], result["second"])
        self.assertEqual(result["first"]["overlay_write_partitions"], [10])
        self.assertEqual(result["writes"], [2, 3])
        self.assertEqual(result["write_bytes"], [4608, 8704])
        self.assertEqual(result["superblock_writes"], [1, 2])

    def test_exact_stop_reset_resume(self):
        parts = [STOP, HOST_RESET, READY, START]
        for i, token in enumerate(parts):
            # Traffic after START belongs to Linux, outside the reset gap.
            traffic = () if token == START else (token + SMC, token + HEADER)
            for replacement in (b"", token[:-1], token * 2, token + b"\n", *traffic):
                with self.subTest(i=i, replacement=replacement), self.assertRaises(RuntimeError):
                    trial.validate(trace(boundary=b"".join(parts[:i] + [replacement] + parts[i+1:])), FRAMES)
        raw = trace()
        for bad in (raw[:-1], raw + SMC, raw + STOP, raw + BOUNDARY + LINUX + STOP,
                    raw.replace(RESET, HOST_RESET), raw.replace(RESET, RESET * 2),
                    raw.replace(ZERO, ZERO + CARD), raw.replace(ZERO, ZERO + FRAME)):
            with self.assertRaises(RuntimeError):
                trial.validate(bad, FRAMES)
        with patch.object(warm_trace, "TRACE_LIMIT", len(raw) - 1), self.assertRaises(RuntimeError):
            trial.validate(raw, FRAMES)

    def test_each_boot_needs_complete_evidence_without_reinitialization(self):
        for missing in (BOOT, ENTRY, SYSTEM, HEADER, UPDATE):
            with self.subTest(missing=missing[:25]):
                self.reject_phase(LINUX.replace(missing, b""))
        for extra in (SETUP, HOST_RESET, RESET, READY, STOP, START, ENTRY, LINUX, b"bad\n"):
            with self.subTest(extra=extra[:25]):
                self.reject_phase(extra + LINUX)

    def test_device_identity_crosses_reset(self):
        # Each individual boot still uses just one handle.
        for before, after in ((b"blk 0x1", b"blk 0x3"), (b"bs 0x5", b"bs 0x4")):
            self.reject_phase(LINUX.replace(before, after))
            null = LINUX.replace(before, before[:-1] + b"0")
            with self.assertRaises(RuntimeError):
                trial.validate(trace(null, null), FRAMES)

    def test_early_interruption_requires_missing_system_read_only_in_first_boot(self):
        early = LINUX.replace(SYSTEM, b"")
        data = trace(first=early)
        result = trial.validate(data, FRAMES, stop_at_loop=True)
        self.assertIs(result["first"]["p8_read_after_entry"], False)
        self.assertIs(result["second"]["p8_read_after_entry"], True)
        with self.assertRaises(RuntimeError):
            trial.validate(data, FRAMES)
        for wrong in (trace(), trace(early, early), trace(second=early),
                      trace(first=early + io(trial.stock.P8.start - 512, 1024))):
            with self.assertRaises(RuntimeError):
                trial.validate(wrong, FRAMES, stop_at_loop=True)

    def test_generated_journal_read_after_header_before_updates(self):
        block = 23
        address = BASE + block * 4096
        read = io(address, 4096)
        write = io(address, 4096, write=True)
        phase = LINUX.replace(UPDATE, read + UPDATE + write)
        result = trial.validate(trace(phase, phase), FRAMES, journal_block=block)
        self.assertEqual(result["journal_header_reads"], [1, 1])
        self.assertEqual(result["journal_header_writes"], [1, 1])
        for bad in (LINUX, LINUX + read, LINUX.replace(HEADER, read + HEADER),
                    phase.replace(read, io(address + 512, 4096)), phase.replace(read, io(address, 512))):
            for raw in (trace(phase, bad), trace(bad, phase)):
                with self.assertRaises(RuntimeError):
                    trial.validate(raw, FRAMES, journal_block=block)
        for invalid in (-1, 0, True, user_fixture.BLOCKS):
            with self.assertRaises(ValueError):
                trial.validate(trace(), FRAMES, journal_block=invalid)

    def test_two_fixed_host_reads_only_while_paused(self):
        block = 42
        sample = BASE + block * 4096
        header = io(BASE, 4096, handle=3)
        book = io(sample, 4096, handle=4)
        pair = header + book
        boundary = STOP + pair + HOST_RESET + READY + pair + START
        raw = trace(boundary=boundary) + pair
        result = trial.validate(raw, FRAMES, witness_block=block)
        self.assertEqual((result["host_inspection_reads"], result["host_inspection_bytes"]), (6, 24576))
        for invalid in (b"", pair*2, book + header, pair.replace(b"bs 0x5", b"bs 0x8"),
                        pair.replace(b"blk 0x3", b"blk 0x1"), pair.replace(b"preadv", b"pwritev"),
                        pair.replace(b"flags 0x0", b"flags 0x1"), pair.replace(b"bytes 4096", b"bytes 512"),
                        header + io(sample + 512, 4096, handle=4)):
            for position in range(3):
                parts = raw.split(pair)
                view = [pair]*3
                view[position] = invalid
                bad = b"".join(parts[i] + view[i] for i in range(3)) + parts[3]
                with self.subTest(position=position, length=len(invalid)), self.assertRaises(RuntimeError):
                    trial.validate(bad, FRAMES, witness_block=block)
        for wrong in (raw + book, raw.replace(START, START + pair, 1),
                      raw.replace(UPDATE, UPDATE + io(sample-512, 1024, write=True))):
            with self.assertRaises(RuntimeError):
                trial.validate(wrong, FRAMES, witness_block=block)
        with self.assertRaises(RuntimeError):
            trial.validate(raw, FRAMES)
        with self.assertRaises(ValueError):
            trial.validate(raw, FRAMES, journal_block=block, witness_block=block)

    def test_no_writes_in_prefix_or_partial_tail_block(self):
        for start, size in ((BASE - 8192, 512), (BASE - 512, 1024),
                            (LIMIT - 512, 1024), (LIMIT, 512)):
            with self.subTest(start=start):
                self.reject_phase(LINUX + io(start, size, write=True))

    def test_superblock_read_before_update_in_each_boot(self):
        aligned = io(BASE + 1024, 1024)
        update = io(BASE + 1024, 1024, write=True)
        prefix = BOOT + ENTRY + SYSTEM
        minimal = prefix + aligned + update
        result = trial.validate(trace(minimal, minimal), FRAMES)
        self.assertEqual(result["write_bytes"], [1024, 1024])
        for invalid in (prefix + UPDATE + HEADER, HEADER + prefix + UPDATE + HEADER,
                        prefix + HEADER + io(BASE + 4096, write=True),
                        prefix + io(BASE + 1024) + UPDATE,
                        prefix + HEADER + io(BASE + 1024, write=True),
                        minimal + io(BASE + 1536, write=True)):
            self.reject_phase(invalid)


if __name__ == "__main__":
    unittest.main()
