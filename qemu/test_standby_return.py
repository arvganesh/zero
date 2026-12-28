"""Offline checks for live power transitions under the same closed cover."""
import copy
import json
import os
import unittest
from unittest.mock import Mock

from . import standby_return as trial


class Standby(unittest.TestCase):
    def test_virtual_state_readback(self):
        qmp = Mock(side_effect=[None, 2])
        trial._set(qmp, "test", 2)
        self.assertEqual(qmp.call_count, 2)
        qmp.assert_called_with("qom-get", path="test", property="zero-sample")
        with self.assertRaises(RuntimeError):
            trial._set(Mock(side_effect=[None, 3]), "test", 2)

    def test_frame_count_and_silent_edge(self):
        for name, steps in trial.PLANS.items():
            self.assertEqual((steps[0], steps[-1]), (0, 0))
            # Each sequence contains exactly one redundant sample.
            self.assertEqual(sum(a == b for a, b in zip(steps, steps[1:])), 1)
            self.assertEqual(trial.Trial(name).frames, len(steps))
        self.assertEqual(trial.PLANS["reopen"][-2:], (2, 0))
        self.assertEqual(set(trial.PLANS["saved"]), set(range(len(trial.power.STATES))))
        self.assertEqual(trial.NOTICE, b"\x81")

    def test_release(self):
        docs = trial.save.ROOT / "docs"
        report = json.loads((docs / "standby-return.json").read_bytes())
        reference = json.loads((docs / "power-return.json").read_bytes())
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(report, control, reference)
        self.assertEqual(report, trial._report(report["cases"], report["admission"]))
        for path, value in (
                ("physical_charging_verified", True), ("physical_suspend_verified", True),
                ("fallback_seconds", 1), ("battery_percentage", 70), ("hardware_ready", True),
                ("pmic_samples", 26), ("pmic_writes", 1), ("event", 22), ("timer", 0), ("unchanged", 0),
                ("admission.reader.mmio_events", 1), ("admission.fixture.rejected.primary_address", 0),
                ("cases.reopen.io.silent_unplug_ns", 2000000000), ("cases.reopen.io.silent_unplug_ns", 19000000000),
                ("cases.reopen.io.silent_unplug_checks", 3), ("cases.saved.io.silent_unplug_ns", 1),
                ("cases.reopen.io.refreshes", ["event"]*9), ("cases.torn.io.thermistor_history", [0]*5),
                ("cases.torn.io.charger_history", [0]*5), ("cases.repair.io.input_history", [1]*6),
                ("cases.saved.io.standby_sha256.charging", reference["cases"]["saved"]["io"]["standby_sha256"]["full"]),
                ("cases.torn.io.preserved_frame", report["cases"]["torn"]["marked_frame"]),
                ("cases.saved.io.preserved_frame", report["cases"]["torn"]["io"]["preserved_frame"]),
                ("cases.saved.io.cover_restores", 2), ("cases.torn.io.touch_transfers", 6),
                ("cases.torn.io.journal_write_bytes", 512), ("cases.reopen.io.journal_writes", 1),
                ("cases.reopen.io.pmic_reads", 54), ("cases.reopen.io.pmic_writes", 1),
                ("cases.saved.boot_model.in_memory", False), ("cases.reopen.linux_boot_areas", [8 << 20]*2),
                ("cases.torn.final_generation", 4), ("cases.repair.frames", 14),
                ("cases.repair.io.msdc_mmio", 1), ("cases.saved.watchdog_events", 0)):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                changed = copy.deepcopy(report)
                obj = changed
                *keys, key = path.split(".")
                for part in keys:
                    obj = obj[part]
                obj[key] = value
                trial.check_result(changed, control, reference)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_STANDBY") == "1" and os.environ.get("ZERO_CAPACITY_QEMU"),
                         "needs the 4 MiB model and local firmware inputs")
    def test_replay(self):
        self.assertEqual(trial.run(os.environ["ZERO_CAPACITY_QEMU"])["unchanged"], 4)


if __name__ == "__main__":
    unittest.main()
