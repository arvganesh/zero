"""Read-only hardware profile tests. No hardware connection or guest launch."""
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import readiness_hw as hw


class Readiness(unittest.TestCase):
    def test_fail_closed_and_redact(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private-user-id.dtb"
            for status, data in [("missing", None), ("invalid", b"private-board-id" * 4),
                                 ("invalid", bytes(0x80001))]:
                if data:
                    path.write_bytes(data)
                report = hw.report(path)
                self.assertEqual(report["capture"], status)
                self.assertFalse(report["ready"])
                self.assertNotIn("private-", json.dumps(report))
                self.assertTrue(all(not row["verified"] and not row["captured"]
                                    for row in report["checks"].values()))

    def test_guest_contract(self):
        groups = hw.requirements()
        self.assertEqual(groups["startup"]["/timer", "clock-frequency"], struct.pack(">I", 13000000))
        self.assertEqual(groups["display"][hw.SCREEN + "/epd", "panel_height"], struct.pack(">I", 1696))
        self.assertIn((hw.SENSOR, "interrupts"), groups["touch"])
        self.assertEqual(groups["storage"][hw.CARD, "non-removable"], b"")

    @unittest.skipUnless((hw.ROOT / "target/ao5-lab/emulator.dtb").is_file()
                         and shutil.which("fdtget"), "local emulator tree required")
    def test_emulator_storage_is_distinct(self):
        result = hw.report(hw.ROOT / "target/ao5-lab/emulator.dtb")
        self.assertEqual(result["capture"], "different")
        self.assertFalse(result["ready"])
        self.assertFalse(result["checks"]["storage"]["captured"])
        self.assertEqual(result["interrupt_route"]["storage_binding"], "simulated_mmc")

    @unittest.skipUnless(hw.CAPTURE.is_file() and shutil.which("fdtget"), "local AO5 capture required")
    def test_local_capture(self):
        report = hw.report()
        self.assertEqual(report["capture"], "matched")
        self.assertEqual(report["dtb_unreserved_bytes"], 128)
        self.assertFalse(report["ready"])
        self.assertEqual(len(report["checks"]), 9)
        self.assertEqual(report["interrupt_route"]["storage_binding"], "falcon_blk")
        self.assertFalse(report["interrupt_route"]["hardware_ready"])
        self.assertEqual(report["interrupt_route"]["intids"]["virtual_timer"], 27)
        with patch.object(hw.irq_map, "validate", side_effect=ValueError):
            mismatch = hw.report()
            self.assertEqual(mismatch["capture"], "different")
            self.assertFalse(mismatch["checks"]["startup"]["captured"])
            self.assertIsNone(mismatch["interrupt_route"])
        self.assertFalse(report["display_route"]["hardware_ready"])
        self.assertEqual(report["display_route"]["panel"]["height"], 1696)
        with patch.object(hw.display_map, "validate", side_effect=ValueError):
            mismatch = hw.report()
            self.assertEqual(mismatch["capture"], "different")
            self.assertFalse(mismatch["checks"]["display"]["captured"])
            self.assertIsNone(mismatch["display_route"])
        self.assertEqual(report["panel_power_route"]["supply"]["regulator"], "LDO4")
        self.assertFalse(report["panel_power_route"]["hardware_ready"])
        with patch.object(hw.panel_power_map, "validate", side_effect=ValueError):
            mismatch = hw.report()
            self.assertEqual(mismatch["capture"], "different")
            self.assertFalse(mismatch["checks"]["display"]["captured"])
            self.assertIsNone(mismatch["display_route"])
            self.assertIsNone(mismatch["panel_power_route"])
        lid = report["lid_route"]
        self.assertFalse(lid["hardware_ready"])
        self.assertFalse(lid["wake_verified"])
        self.assertIsNone(lid["probes"])
        self.assertEqual(lid["hall"]["pin"], 14)
        self.assertEqual(lid["pin_controller"]["parent_intid"], report["touch_route"]["eint"]["intid"])
        with patch.object(hw.lid_map, "validate", side_effect=ValueError):
            mismatch = hw.report()
            self.assertEqual(mismatch["capture"], "different")
            self.assertFalse(mismatch["checks"]["sleep"]["captured"])
            self.assertTrue(mismatch["checks"]["touch"]["captured"])
            self.assertIsNone(mismatch["lid_route"])
        self.assertFalse(report["touch_route"]["hardware_ready"])
        self.assertEqual(report["touch_route"]["eint"]["intid"], 118)
        with patch.object(hw.touch_map, "validate", side_effect=ValueError):
            mismatch = hw.report()
            self.assertEqual(mismatch["capture"], "different")
            self.assertFalse(mismatch["checks"]["touch"]["captured"])
            self.assertIsNone(mismatch["touch_route"])
        for row in report["checks"].values():
            self.assertTrue(row["captured"] and row["model"] and row["gap"])
            self.assertFalse(row["verified"])
        self.assertNotIn("/", json.dumps(report))
        with patch.object(hw, "query", side_effect=FileNotFoundError):
            self.assertEqual(hw.report()["capture"], "unavailable")

    @unittest.skipUnless(hw.CAPTURE.is_file() and shutil.which("fdtget"), "local AO5 capture required")
    def test_mismatches(self):
        # Mutate only the in-memory snapshot, keeping the saved capture intact.
        data = hw.CAPTURE.read_bytes()
        for token, name in [(b"mediatek,mtu3", "usb"), (b"mediatek,wifi", "wifi"),
                            (b"focaltech,fts", "touch"), (b"falcon_blk", "storage"),
                            (b"rohm,bd71828", "charging"), (b"fiti,pmic-fp9937", "display"),
                            (b"amzn,hall", "sleep"), (b"hall_int_n", "sleep"),
                            (b"wakeup-source", "sleep"), (b"registered-in-atf", "watchdog")]:
            with self.subTest(area=name):
                altered = data.replace(token, b"X" * len(token))
                checks, _ = hw.compare(altered)
                self.assertFalse(checks[name])
        offset = struct.unpack_from(">I", data, 16)[0]
        conflict = bytearray(data)
        struct.pack_into(">Q", conflict, offset, 0x40000000)
        checks, _ = hw.compare(conflict)
        self.assertFalse(checks["startup"])


if __name__ == "__main__":
    unittest.main()
