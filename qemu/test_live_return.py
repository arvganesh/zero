"""Offline saved-evidence and negative checks for the monitored reader."""
import copy
import json
import os
import unittest
from unittest.mock import patch

from . import live_mailbox as protocol, live_return as live


class Runtime(unittest.TestCase):
    def test_pulse_checks_all_four_words(self):
        valid = protocol._pulse(6)

        def read(data):
            with patch.object(live, "PULSE", 0):
                return live._pulse(data, protocol.NUMBER)

        self.assertEqual(read(valid), 6)
        for bad, _ in protocol._bit_errors():
            with self.assertRaises(RuntimeError):
                read(bad)
        for data in (protocol._pulse(0), protocol._pulse(1, protocol.NUMBER - 1)):
            with self.assertRaises(RuntimeError):
                read(data)

    def test_dialog_overlay_keeps_sheet_and_changes_background(self):
        home = bytes([240]) * (1272 * 1696)
        first = bytes([21]) * len(home)
        expected = bytearray([188]) * len(home)
        for y in range(558, 1138):
            offset = y * 1272 + 140
            expected[offset:offset+992] = bytes([21]) * 992
        live._check_dialog(first, home, expected)
        for point in (0, 558*1272+139, 558*1272+140, 1137*1272+1131, 1137*1272+1132, len(home)-1):
            with self.subTest(point=point), self.assertRaises(RuntimeError):
                bad = expected.copy()
                bad[point] ^= 1
                live._check_dialog(first, home, bad)

    def test_fault_is_private(self):
        power = (live.ROOT / "src/bin/power.rs").read_text()
        self.assertEqual(power.count(live.WAIT), 1)
        self.assertNotIn(live.FAULT, power)
        self.assertNotIn("0x1e", power)
        self.assertEqual(live.TRIGGER, b"\x1e")
        self.assertIn("2: b 2b", live.FAULT)

    def test_report_rejects_crossed_controls(self):
        report = json.loads((live.ROOT / "docs/live-watch.json").read_bytes())
        control = json.loads((live.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        live.check_result(report, control)
        for key, value in (
                ("hardware_ready", True), ("verified_backup_bytes", 4096),
                ("automatic_hardware_fallback_verified", True), ("temporary_boot", "verified"),
                ("recovery", "verified"), ("host_resets", 1), ("interval_ns", 0),
                ("fixture_sha256", report["reader_sha256"]),
                ("cases.prompt.observed.accepted", 1), ("cases.prompt.observed.frozen_ns", live.FIRST),
                ("cases.prompt.timer.pulses", 2), ("cases.prompt.watchdog_events", 0),
                ("cases.reading.timer.arms", 2), ("cases.reading.timer.pending_after_reset", True),
                ("cases.reading.observed.samples", 0), ("cases.reading.timer.last_check_ns", live.FIRST),
                ("cases.reading.timer.reset_ns", 0), ("cases.reading.observed.counter", 0),
                ("cases.reading.io.msdc_mmio", 1), ("cases.reading.io.guest_block_writes", 1),
                ("cases.reading.io.guest_block_reads", 1), ("cases.standby.timer.expirations", 2),
                ("cases.standby.observed.pc", 0), ("cases.standby.observed.accepted", 1),
                ("cases.standby.stock.base_unchanged", False), ("cases.standby.frames", 6),
                ("cases.healthy.guest_resets", 0), ("cases.healthy.timer.expirations", 1),
                ("cases.healthy.timer.acknowledgments", 0), ("cases.healthy.timer.pulses", 1),
                ("cases.healthy.trial_sha256", report["fixture_sha256"]),
                ("cases.healthy.observed.idle_ns", 10**9), ("cases.healthy.observed.standby_checks", 1),
                ("cases.healthy.observed.reading_checks", 0), ("cases.healthy.observed.page", 1),
                ("cases.healthy.observed.bookmarks", 0), ("cases.healthy.observed.wake_same_frame", False)):
            with self.subTest(field=key), self.assertRaises(RuntimeError):
                row = damaged = copy.deepcopy(report)
                *path, last = key.split(".")
                for part in path:
                    row = row[part]
                row[last] = value
                live.check_result(damaged, control)

    def test_integrity_of_console_boundary(self):
        before = b"PASS ARM32 SVC\nRETURN confirm\n"
        after = b"U-Boot\n" + live.stock.LOOP + b"\n" + live.stock.MOUNT
        with patch.object(live.stock, "_serial", return_value=True) as parse:
            self.assertTrue(live._serial(before, before + after, "prompt"))
            parse.assert_called_once_with(after, True, boot_mib=8)
            for damaged in (after, before + live.guest.CONFIRMED + after, before + after * 2,
                            before + after + b"ROOM ", before + after + b"PASS ARM32"):
                with self.assertRaises(RuntimeError):
                    live._serial(before, damaged, "prompt")


@unittest.skipUnless(os.getenv("ZERO_TEST_LIVE") == "1" and os.getenv("ZERO_LIVE_QEMU"),
                     "requires local emulator and archived control")
class Emulator(unittest.TestCase):
    def test_all_cases(self):
        result = live.run(os.environ["ZERO_LIVE_QEMU"])
        self.assertEqual(set(result["cases"]), {"prompt", "reading", "standby", "healthy"})


if __name__ == "__main__":
    unittest.main()
