"""Generated one-process traces. No firmware, emulator or disk is needed."""
import unittest

from . import warm_trace as trial
from .test_idle_card import access
from .test_stock_geometry import SETUP, BOOT, ENTRY, SYSTEM, HEADER, UPDATE


START = b"runstate_set current_run_state 6 (prelaunch) new_state 9 (running)\n"
STOP = b"runstate_set current_run_state 9 (running) new_state 4 (paused)\n"
RESET = b"qmp_enter_system_reset {}\n"
READY = b"runstate_set current_run_state 4 (paused) new_state 6 (prelaunch)\n"
LINUX = BOOT + ENTRY + SYSTEM + HEADER + UPDATE


def write(register, address):
    return access(register, op="write").replace(b"value 0x0", f"value {address:#x}".encode())


FRAME = write(0x1400df08, 0x47400000) + write(0x15007f00, 0x47000000) + write(0x1500af00, 0x47400000)
TOUCH = write(0x1100019c, 0x47a01000) + write(0x110001a0, 0x47a01040)
READER = TOUCH * 3 + FRAME * 7


def trace(zero=b"", stock=LINUX):
    return SETUP + START + zero + STOP + RESET + READY + START + stock + STOP


class WarmTrace(unittest.TestCase):
    def test_two_launches_one_snapshot(self):
        for case in ("refused", "stalled", "reading"):
            with self.subTest(case=case):
                idle, stock = trial.validate(trace(READER if case == "reading" else b""), case)
                self.assertEqual(idle["snapshot_setup_writes"], 2)
                self.assertEqual(idle["msdc_mmio"], 0)
                self.assertEqual(idle["guest_block_reads"], 0)
                self.assertEqual(idle["guest_block_writes"], 0)
                self.assertEqual(idle.get("touch_transfers"), 3 if case == "reading" else None)
                self.assertEqual(stock["overlay_write_partitions"], [10])
                self.assertEqual(stock["kernel_read_bytes"], 10658807)
                self.assertTrue(stock["stock_arm32_entry"])
        with self.assertRaises(ValueError):
            trial.validate(trace(), "unknown")

    def test_exact_boundaries_and_empty_reset_gap(self):
        parts = [SETUP, START, READER, STOP, RESET, READY, START, LINUX, STOP]
        for i, part in enumerate(parts):
            for replacement in (b"", part + part, part[:-1], b" " + part):
                with self.subTest(i=i), self.assertRaises(RuntimeError):
                    trial.validate(b"".join(parts[:i] + [replacement] + parts[i+1:]), "reading")
        for i in (0, 1, 4, 5, 6, 9):
            for extra in (SETUP, ENTRY, UPDATE, BOOT, access(0x11002014), b"\n"):
                with self.subTest(i=i, extra=extra[:10]), self.assertRaises(RuntimeError):
                    trial.validate(b"".join(parts[:i] + [extra] + parts[i:]), "reading")
        for malformation in (READY + RESET, RESET + RESET, READY, RESET,
                             RESET.replace(b"{}", b"null") + READY):
            with self.assertRaises(RuntimeError):
                trial.validate(trace().replace(RESET + READY, malformation), "stalled")

    def test_stopped_setup_and_zero_phase(self):
        for bad in (SETUP.replace(b"0x5", b"0x8", 1), SETUP.replace(b"pwritev", b"preadv")):
            with self.assertRaises(RuntimeError):
                trial.validate(trace().replace(SETUP, bad), "refused")
        for bad in (b"", READER + FRAME, READER + TOUCH[:12], access(0x11002014),
                    READER + BOOT, ENTRY + READER, READER + UPDATE, READER + SETUP,
                    READER + access(0x11230000), READER + access(0x11cd0000)):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(bad), "reading")
        for case in ("stalled", "refused"):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(access(0x11002014)), case)

    def test_every_incomplete_prefix_fails(self):
        complete = trace(READER)
        for end in range(len(complete)):
            with self.assertRaises(RuntimeError):
                trial.validate(complete[:end], "reading")

    def test_second_instruction_requires_immediately_preceding_entry(self):
        later = ENTRY.replace(b"600001d3 -ZC-", b"800001d3 N---").replace(b"R03=00000000", b"R03=0000000c")
        following = later.replace(b"R15=40008000", b"R15=40008004")
        for group in (ENTRY + following, ENTRY + later + following):
            trial.validate(trace(stock=LINUX.replace(ENTRY, group)), "stalled")
        for group in (following, following + ENTRY, ENTRY + following + ENTRY,
                      ENTRY + following + following, ENTRY + SYSTEM + following,
                      ENTRY + following.replace(b"R02=44", b"R02=45"),
                      ENTRY + following.replace(b"800001d3", b"80000110")):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(stock=LINUX.replace(ENTRY, group)), "stalled")

    def test_complete_stock_records_only(self):
        for extra in (b"unknown\n", b"\n", START, STOP, RESET, READY, SETUP, BOOT[:-1],
                      access(0x11002014), ENTRY[1:], ENTRY.replace(b"R02=44", b"R02=40"),
                      ENTRY.replace(b"R15=40008000", b"R15=40008004"),
                      ENTRY.replace(b"R04=00000000", b"R04=bad")):
            with self.subTest(extra=extra[:36]), self.assertRaises(RuntimeError):
                trial.validate(trace(stock=LINUX + extra), "stalled")
        for missing in (BOOT, ENTRY, SYSTEM, HEADER, UPDATE):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(stock=LINUX.replace(missing, b"")), "refused")
        # Adjacent entry samples can differ in scratch registers, as in the
        # cold boot. A repeated entry after disk activity is another launch.
        adjacent = ENTRY + ENTRY.replace(b"R03=00000000", b"R03=00000001")
        trial.validate(trace(stock=LINUX.replace(ENTRY, adjacent)), "stalled")
        with self.assertRaises(RuntimeError):
            trial.validate(trace(stock=LINUX + ENTRY), "stalled")


if __name__ == "__main__":
    unittest.main()
