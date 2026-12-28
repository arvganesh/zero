"""Boot selection, reset provenance and real ARM32 firmware control flow in QEMU."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from qemu import boot_once_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS


class Selection(unittest.TestCase):
    def test_rust_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "test"
            source = Path(__file__).with_name("boot_once.rs")
            subprocess.run(["rustc", "--edition", "2024", "-Dwarnings", "--test",
                            source, "-o", binary], check=True, timeout=30)
            subprocess.run([binary], check=True, timeout=5)

    def test_refuse_stale_or_different_boot_route(self):
        words = (0, 0, 0, 0, 2, 5, 1)
        marker = struct.pack("<4I", 0, 4, 10, 0x52544e33)
        for case in ("stalled_after_check", "late_expiry"):
            trial._record(case, words, marker)
            for i in range(len(words)):
                bad = words[:i] + (words[i] ^ 1,) + words[i+1:]
                with self.assertRaises(RuntimeError):
                    trial._record(case, bad, marker)
            with self.assertRaises(RuntimeError):
                trial._record(case, words, bytes(16))
        trial._record("idle_entry", words, bytes(16))
        with self.assertRaises(RuntimeError):
            trial._record("idle_entry", words, marker)

    def test_reset_must_follow_watchdog(self):
        def monitor():
            m = object.__new__(trial.Monitor)
            m.expirations = m.resets = 0
            m.command = Mock(return_value=1)
            return m

        watchdog = {"event": "WATCHDOG", "data": {"action": "reset"}}
        reset = {"event": "RESET", "data": {"guest": True, "reason": "guest-reset"}}
        host = {"event": "RESET", "data": {"guest": False, "reason": "host-qmp-system-reset"}}
        for events in ([host], [reset], [watchdog, host], [watchdog, watchdog],
                       [watchdog, reset, reset], [watchdog, reset, watchdog],
                       [{"event": "WATCHDOG", "data": {"action": "pause"}}],
                       [watchdog, {"event": "RESET", "data": {"guest": True}}]):
            with self.assertRaises(RuntimeError):
                m = monitor()
                for event in events:
                    m.event(event)
        m = monitor()
        with self.assertRaises(RuntimeError):
            m.verify(1)
        m.event(watchdog)
        with self.assertRaises(RuntimeError):
            m.verify(1)
        m.event(reset)
        m.verify(1)
        m.command.return_value = 2
        with self.assertRaises(RuntimeError):
            m.verify(1)

    def test_damage_affects_only_image(self):
        flat = b"A" * trial.LENGTH
        image, original = trial._inputs("accepted", flat)
        damaged, same_ticket = trial._inputs("damaged", flat)
        self.assertEqual(image, flat)
        self.assertEqual(same_ticket, original)
        self.assertEqual(damaged[1:], flat[1:])
        self.assertNotEqual(damaged[0], flat[0])
        self.assertEqual(trial._inputs("torn", flat), (flat, original[:12] + bytes(4)))
        self.assertEqual(trial._inputs("empty", flat), (flat, bytes(16)))


@unittest.skipUnless(sys.platform == "darwin", "macOS native font build required")
class BootOnce(unittest.TestCase):
    def test_diskless_automatic_fallback(self):
        import amaro
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            tree = root / "public.dtb"
            tree.write_bytes(compile_tree(DTS))
            amaro.reading_room(root, tree, amaro.DEMO_SHELF[:1], ram_shelf=True)
            digest = hashlib.sha256((root / "reader.elf").read_bytes()).hexdigest()
            result = trial.run(amaro.QEMU, root)
        self.assertEqual(result["reader_sha256"], digest)
        self.assertFalse(result["hardware_ready"])
        self.assertFalse(result["physical_recovery_verified"])
        self.assertEqual(result["mmc_events"], 0)
        self.assertEqual(len(set(result["trial_sha256"].values())), 3)
        self.assertNotIn(tmp, json.dumps(result))
        expected = {"empty": (1, 0), "torn": (2, 0), "damaged": (4, 0), "accepted": (5, 0),
                    "idle_entry": (5, 1), "stalled_after_check": (5, 1), "late_expiry": (5, 1)}
        self.assertEqual(result["cases"].keys(), expected.keys())
        for key, (decision, resets) in expected.items():
            row = result["cases"][key]
            self.assertEqual(row["first_decision"], decision)
            self.assertEqual(row["last_decision"], 1 if resets else decision)
            self.assertEqual(row["resets"], resets)
            self.assertEqual(row["boots"], resets + 1)
            self.assertTrue(row["request_cleared"])
            self.assertEqual(row["outcome"], "read, sleep, wake, exit")


if __name__ == "__main__":
    unittest.main()
