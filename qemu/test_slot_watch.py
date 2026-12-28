"""Control-flow and display evidence for the diskless slot observer."""
import mmap
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from qemu import slot_watch as watch


class Evidence(unittest.TestCase):
    def test_arm_wait_sites(self):
        offset = watch.high_trial.ENTRY - watch.high_trial.RAM
        with mmap.mmap(-1, offset + 0x200000) as memory:
            struct.pack_into("<III", memory, offset, 0xE320F003, 0, 0xEAFFFFFE)
            self.assertTrue(watch._stalled(memory, "R15=46008004", "idle"))
            self.assertTrue(watch._stalled(memory, "R15=46008008", "late"))
            for text in ("PC=46008004", "R15=46008000", "R15=46008006",
                         "R15=40008004", "R15=46200000", "R15=bad"):
                for mode in ("idle", "late"):
                    self.assertFalse(watch._stalled(memory, text, mode))
            memory[offset] ^= 1
            memory[offset + 10] ^= 1
            self.assertFalse(watch._stalled(memory, "R15=46008004", "idle"))
            self.assertFalse(watch._stalled(memory, "R15=46008008", "late"))

    def test_park_requires_both_rom_instructions(self):
        monitor = Mock()
        line = "0000000000000074: 0xd503205f 0x17ffffff\r\n"
        monitor.command.return_value = line
        for text in ("PC=0000000000000074", "PC=0000000000000078"):
            self.assertTrue(watch._parked(monitor, text))
        monitor.command.reset_mock()
        for text in ("R15=00000074", "PC=76", "PC=00010000", "PC=46008000"):
            self.assertFalse(watch._parked(monitor, text))
        monitor.command.assert_not_called()
        for invalid in (line.replace("74:", "68:"), line.replace("205f", "207f"),
                        line.replace("17ffffff", "17fffffe"), "bad"):
            monitor.command.return_value = invalid
            self.assertFalse(watch._parked(monitor, "PC=74"))

    def test_no_crossing_an_expiry_before_wait_site(self):
        m = Mock(resets=0, expirations=1)
        with self.assertRaisesRegex(RuntimeError, "expired"):
            watch._wait_site(m, b"", "idle")


class Observation(unittest.TestCase):
    def run_mode(self, mode, screens, *, attached=False, running=False):
        expected = int(mode in ("idle", "late", "interrupt"))
        vm, uart, monitor = Mock(), Mock(), Mock(resets=0, expirations=0)
        vm.wait.return_value = 0
        monitor.regs.return_value = "PC=00000000"
        status = iter([{"running": running}, {"status": "shutdown"}])
        self.cmds, self.stages = [], []

        def command(name, **kwargs):
            self.cmds.append(name)
            if name == "query-block":
                return ["disk"] if attached else []
            if name == "query-status":
                return next(status)
            self.assertIn(name, ("cont", "quit", "input-send-event"))

        def verify(count):
            if count:
                self.assertEqual(count, expected)
                self.assertIn(mode, self.stages)
                monitor.resets = monitor.expirations = count

        monitor.command.side_effect = command
        monitor.verify.side_effect = verify
        with patch.object(watch.boot_once_trial, "Monitor", return_value=monitor), \
                patch.object(watch.commit_trial, "Console") as console, \
                patch.object(watch, "_wait_site") as site, \
                patch.object(watch.high_trial, "_screen",
                             side_effect=[dict(panel_y4=i) for i in screens]):
            result = watch.observe(vm, uart, None, Path("."), 102, mode, self.stages.append)
            self.assertEqual(site.call_count, int(mode != "normal"))
            self.assertEqual(console.return_value.quiet.call_count, int(mode != "normal"))
            self.assertEqual(self.cmds.count("cont"), 1)
            self.assertEqual(self.cmds[-1], "quit")
            self.assertEqual(result["resets"], expected)
            self.assertEqual(result["expirations"], expected)
            self.assertEqual(result["screens"], len(screens))
            self.assertEqual(result["parked"], mode == "park")
            self.assertEqual(result["wake_restored"], mode != "park")

    def test_order_and_reset_provenance(self):
        for mode in ("park", "normal", "idle", "late", "interrupt"):
            with self.subTest(mode=mode):
                frames = [] if mode == "park" else [1, 2, 3, 4, 5, 4]
                if mode == "late":
                    frames = [1, 2, 3] + frames
                self.run_mode(mode, frames)
                expected = ["paused"] + ([] if mode == "normal" else [mode])
                if mode != "park":
                    expected += ["home", "wake"]
                self.assertEqual(self.stages, expected)

    def test_refuses_live_or_storage_backed_start(self):
        for invalid in (dict(attached=True), dict(running=True)):
            with self.assertRaisesRegex(RuntimeError, "paused"):
                self.run_mode("normal", [], **invalid)
            self.assertNotIn("cont", self.cmds)

    def test_reject_unchanged_standby_and_wrong_wake(self):
        for frames in ([1, 2, 3, 4, 4, 4], [1, 2, 3, 4, 5, 3], [1, 2, 2, 4, 5, 4]):
            with self.assertRaisesRegex(RuntimeError, "display"):
                self.run_mode("normal", frames)
            self.assertNotIn("wake", self.stages)
        with self.assertRaisesRegex(RuntimeError, "distinct"):
            self.run_mode("late", [1, 2, 2])


if __name__ == "__main__":
    unittest.main()
