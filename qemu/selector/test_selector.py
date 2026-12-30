import subprocess
import sys
import time
import unittest
from pathlib import Path


class SelectorTests(unittest.TestCase):
    def run_menu(self, *args):
        return subprocess.check_output(
            [sys.executable, Path(__file__).with_name("run.py"), *args],
            text=True, timeout=20, stdin=subprocess.DEVNULL,
        )

    def test_default_ignores_unknown_input(self):
        start = time.monotonic()
        log = self.run_menu("--key", "invalid")
        self.assertGreaterEqual(time.monotonic() - start, 5)
        self.assertIn("Timeout\nKindle OS ready", log)
        self.assertNotIn("Starting Zero", log)

    def test_manual(self):
        for key, target in [("1", "Kindle OS"), ("2", "Zero")]:
            with self.subTest(key=key):
                log = self.run_menu("--key", key)
                self.assertIn(target + " ready", log)
                self.assertNotIn("Timeout", log)
                self.assertNotIn("Recovery", log)

    def test_failed_trial(self):
        for fault, marker in [("fail", "Zero startup failed"), ("hang", "Recovery boot")]:
            with self.subTest(fault=fault):
                log = self.run_menu("--key", "2", "--fault", fault)
                self.assertEqual(log.count("Starting Zero"), 1)
                self.assertIn(marker + "\nKindle OS ready", log)
                self.assertNotIn("Zero ready", log)
