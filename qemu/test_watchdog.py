"""Test diskless QEMU restart boundaries using the isolated AO5 diagnostic."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import watchdog


class Watchdog(unittest.TestCase):
    def test_rehearsal(self):
        with tempfile.TemporaryDirectory() as folder:
            result = watchdog.run(Path(folder), amaro.QEMU, amaro.LIVE_DTB)
        self.assertEqual(result["scope"], "qemu-only")
        self.assertNotIn(folder, json.dumps(result))
        self.assertEqual(result["virtual_budget_ns"], 20_000_000)
        self.assertEqual(result["reset_limit"], 2)
        for name, outcome, resets, expirations in [
                ("healthy", "completed", 0, 0),
                ("transient", "recovered", 1, 1),
                ("persistent", "retry_limit", 2, 3)]:
            with self.subTest(name=name):
                self.assertEqual(result[name], dict(outcome=outcome, resets=resets,
                                                    expirations=expirations,
                                                    generations=list(range(1, resets + 2))))

    def test_stale_state_fails(self):
        # A successful QMP acknowledgement or RESET event alone is insufficient.
        monitor = object.__new__(watchdog.Monitor)
        monitor.resets = 0

        def reset(name):
            if name == "system_reset":
                monitor.resets += 1
            return {"running": False}

        monitor.command = reset
        for regs in ("R12=48414e47", "PC=0000000040000000 X12=0000000048414e47"):
            with self.subTest(regs=regs):
                monitor.regs = lambda: regs
                with self.assertRaisesRegex(RuntimeError, "initial trampoline"):
                    monitor.reset()

    def test_ack_without_reset_event_fails(self):
        monitor = object.__new__(watchdog.Monitor)
        monitor.resets = 0
        # Simulate stop and reset acknowledgements, then no RESET event.
        with patch.object(monitor, "command", side_effect=[{}, {}, {"running": False}, TimeoutError]):
            with self.assertRaises(TimeoutError):
                monitor.reset()
        self.assertEqual(monitor.resets, 0)

    def test_invalid_capture_cannot_launch(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(watchdog, "compile_arm") as compile_arm:
            raw = Path(folder) / "truncated.dtb"
            raw.write_bytes(bytes(40))
            with self.assertRaises(ValueError):
                watchdog.run(Path(folder), amaro.QEMU, raw)
            compile_arm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
