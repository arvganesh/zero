"""Check the recorded standby sequence against two independent progress controls."""
import json
import unittest

from . import open_standby as trial


class OpenStandby(unittest.TestCase):
    def test_release(self):
        raw = (trial.save.ROOT / "docs/open-standby.json").read_bytes()
        refs = trial.references()
        trial.check_result(json.loads(raw), *refs)
        for key, value in (("hardware_ready", True), ("physical_charging_verified", True),
                           ("physical_suspend_verified", True), ("fallback_seconds", 30),
                           ("battery_percentage", 50), ("admission.reader.mmio_events", 1),
                           ("cases.torn.io.thermistor_history", [0] * 4), ("cases.saved.io.pmic_writes", 1),
                           ("cases.repair.io.ignored_open_events", 0), ("cases.saved.io.longest_gap_ns", 9000000000),
                           ("cases.saved.io.silent_change_checks", 0), ("cases.reopen.io.silent_change_ns", 19000000000),
                           ("cases.saved.io.standby_sha256.charging", "0" * 64),
                           ("cases.torn.io.refreshes", ["event"] * 3), ("cases.torn.io.preserved_frame", "0" * 64),
                           ("cases.reopen.io.key_restores", 0), ("cases.saved.io.touch_transfers", 10),
                           ("cases.torn.linux_boot_areas", [8388608] * 2)):
            doc = row = json.loads(raw)
            *prefix, leaf = key.split(".")
            for part in prefix:
                row = row[part]
            row[leaf] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                trial.check_result(doc, *refs)
