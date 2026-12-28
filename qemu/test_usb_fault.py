"""Regression checks for isolated post-acknowledgement USB timeout handling."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from qemu import usb_fault


class UsbFault(unittest.TestCase):
    def test_only_staged_files_change(self):
        root = Path(__file__).resolve().parents[1]
        files = {Path("src/bin") / name: marker for name, marker in (
            ("scheduler.rs", b"USB watchdog task=4 reason=6"),
            ("usb_shelf.rs", b"if done && current.is_some()"),
            ("ram_shelf.rs", b"USB repeat denied and candidate rejected"))}
        before = {path: (root / path).read_bytes() for path in files}
        with tempfile.TemporaryDirectory() as work:
            usb_fault._inject(Path(work))
            for path, marker in files.items():
                with self.subTest(file=path):
                    self.assertEqual((root / path).read_bytes(), before[path])
                    self.assertNotIn(marker, before[path])
                    self.assertEqual((Path(work) / path).read_bytes().count(marker), 1)

    @unittest.skipUnless(os.getenv("ZERO_BELLATRIX_QEMU") and
                         Path("../pw7-diagnostics/live/hardware.dtb").is_file(),
                         "requires Bellatrix4 and an existing local tree")
    def test_watchdog_after_done(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            report = usb_fault.run(folder, Path(os.environ["ZERO_BELLATRIX_QEMU"]))
            self.assertNotIn(work, json.dumps(report))
            self.assertEqual(report["reader_sha256"],
                             hashlib.sha256((folder / "usb.elf").read_bytes()).hexdigest())
            self.assertNotEqual(report["reader_sha256"], report["diagnostic_sha256"])
            self.assertEqual(report["simulation"], "passed")
            self.assertTrue(report["control_opened"])
            self.assertGreater(report["candidate_bytes"], 4096)
            self.assertEqual((report["watchdog_task"], report["watchdog_reason"]), (4, 6))
            self.assertEqual((report["original_page"], report["original_marks"]), (2, 1))
            self.assertTrue(report["original_unchanged"])
            self.assertTrue(report["panel_restored"])
            self.assertEqual(report["scratch_verified_bytes"], 65536)
            self.assertEqual(report["cleared_candidate_bytes"], 16777216)
            self.assertEqual((report["block_devices"], report["resets"]), (0, 0))
            self.assertFalse(report["candidate_mountable"])
            self.assertFalse(report["second_import"])
            self.assertFalse(report["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
