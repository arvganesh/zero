"""Display confirmation must precede a successful page checkpoint."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import amaro
from qemu import panel_trial as trial, persistence


class Evidence(unittest.TestCase):
    def test_scans_count_only_real_triggers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "panel.log"
            for broken in (b"", b"no events", b"memory_region_ops_write cpu 0 addr 0x11230000 value 0x7 size 4"):
                path.write_bytes(broken)
                with self.assertRaises(RuntimeError):
                    trial.scan_count(path)
            path.write_text("memory_region_ops_read cpu 0 addr 0x14006000 value 0x7 size 4\n"
                            "memory_region_ops_write cpu 0 addr 0x14006000 value 0x0 size 4\n"
                            "memory_region_ops_write cpu 0 addr 0x14006000 value 0x70 size 4\n"
                            "memory_region_ops_write cpu 0 addr 0x14006000 value 0x7 size 4\n")
            self.assertEqual(trial.scan_count(path), 1)

    def test_shutdown_does_not_imply_success(self):
        # The guest uses the same shutdown SVC after a fault as on normal exit.
        # Ignore any later serial data, even if QEMU returns a zero exit code.
        with tempfile.TemporaryDirectory() as tmp, persistence.profile(Path(tmp)) as state:
            args = [sys.executable, "-c",
                    "print('ERROR display unconfirmed');print('ZEROFOCUS1 1');print('DONE micro')"]
            for profile in (state, None):
                with self.subTest(enabled=bool(profile)), patch("sys.stdout") as out:
                    with self.assertRaisesRegex(RuntimeError, "refresh failed"):
                        persistence.run(args, profile)
                    out.buffer.write.assert_not_called()
            self.assertIsNone(state.get("focus", None))

    def test_storage_rejected_before_launch(self):
        for flag in ("-drive", "-bios", "-sd", "-blockdev"):
            with self.assertRaises(ValueError):
                trial.exercise([flag], None, None, "control")


@unittest.skipUnless(sys.platform == "darwin" and amaro.LIVE_DTB.is_file(), "Mac and saved DTB required")
class EmulatedReader(unittest.TestCase):
    def test_refresh_and_save(self):
        result = trial.run()
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["mmc_events"], 0)
        cases = result["cases"]
        for case in ("control", "lost_frame_irq", "lost_both_irqs"):
            self.assertEqual(cases[case], dict(scans=4, confirmed=4, saved_page=3))
        for case in ("partial_release", "missing_frame"):
            self.assertEqual(cases[case], dict(scans=3, confirmed=2, saved_page=1))
        self.assertEqual(cases["stale_before_submit"], dict(scans=2, confirmed=2, saved_page=1))


if __name__ == "__main__":
    unittest.main()
