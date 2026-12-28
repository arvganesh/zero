"""Test Mac gauge parsing and bad/missing reports without a physical device."""
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import battery


class Gauge(unittest.TestCase):
    def test_mac(self):
        for level in (0, 1, 57, 99, 100):
            for status in ("charging", "discharging", "charged", "not charging", "unknown", "AC attached"):
                report = f"Now drawing from 'AC Power'\n -InternalBattery-0 (id=42)\t{level}%; {status};"
                value = battery.decode(report)
                self.assertEqual(value & 255, level)
                self.assertEqual(bool(value & battery.CHARGING), status == "charging")
                self.assertEqual(bool(value & battery.DISCHARGING), status == "discharging")
                self.assertEqual(value & ~1023, battery.MAGIC)

    def test_unknown(self):
        for report in ("", "UPS 60%; charging;", "InternalBattery-0 1900%; charged;",
                       "InternalBattery-0 -1%; charging;",
                       "InternalBattery-0 50%; charging; present: false",
                       "InternalBattery-0 2%; discharging; present:false",
                       "InternalBattery-0 101%; discharging;"):
            self.assertEqual(battery.decode(report), 0)

    def test_headless_launch_has_no_host_sample(self):
        low = battery.MAGIC | battery.DISCHARGING | 2
        with patch.object(battery, "sample", return_value=low) as read:
            args = battery.loader()
            read.assert_not_called()
            self.assertIn("data=0x0,", args[1])
            with tempfile.TemporaryDirectory() as folder, patch.object(sys, "platform", "darwin"):
                with battery.monitor(args, Path(folder)):
                    self.assertEqual(args[:2], battery.loader(low))
                    read.assert_called_once_with()

    def test_virtual_update(self):
        # Run one immediate refresh in a dedicated, temporary RAM file.
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(sys, "platform", "darwin"),
              patch.object(battery, "sample", return_value=battery.MAGIC | 88)):
            path = Path(folder)
            with battery.monitor([], path, interval=.01):
                with (path/"gauge-ram").open("rb", buffering=0) as stream:
                    for _ in range(100):
                        stream.seek(battery.OFFSET)
                        value = struct.unpack("<I", stream.read(4))[0]
                        if value:
                            break
                        time.sleep(.01)
                    self.assertEqual(value, battery.MAGIC | 88)


if __name__ == "__main__":
    unittest.main()
