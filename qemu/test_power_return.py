"""Offline checks for power, standby frames, restart and journal evidence."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import build_power, power_return as power


class Evidence(unittest.TestCase):
    def test_scope_and_history(self):
        docs = power.save.ROOT / "docs"
        report = json.loads((docs / "power-return.json").read_bytes())
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        power.check_result(report, control)
        self.assertEqual(report, power._report(report["cases"], report["admission"]))
        for field, wrong in (
                ("profile", "sim-live-journal"), ("hardware_ready", True), ("physical_suspend_verified", True),
                ("battery_percentage", 75), ("physical_charging_verified", True), ("pmic_reads", 119),
                ("admission.reader.rejected.primary_address", 0), ("admission.fixture.rejected.reserved_buffer", 1),
                ("admission.fixture.reader_sha256", report["reader_sha256"]), ("admission.reader.mmio_events", 1),
                ("admission.fixture.writable_image_unchanged", False), ("cases.torn.io.pmic_tx", 0x41a02000),
                ("cases.torn.io.pmic_rx", power.PAGE), ("cases.saved.io.charger_history", [0]*7),
                ("cases.repair.io.input_history", [0, 0, 0]), ("cases.torn.io.thermistor_history", [0, 0, 0]),
                ("cases.reopen.io.standby_sha256.charging", "a"*64), ("cases.saved.io.standby_sha256.full", ""),
                ("cases.torn.io.cover_restores", 4), ("cases.saved.io.pmic_rx_bytes", 55),
                ("cases.reopen.io.pmic_reads", 41), ("cases.reopen.io.pmic_writes", 1),
                ("cases.reopen.io.checks_while_charging", 1), ("cases.torn.io.checks_while_charging", 2),
                ("cases.torn.io.journal_header_reads", 0), ("cases.repair.io.guest_block_writes", 1),
                ("cases.saved.frames", 4), ("cases.reopen.marked_frame", "0"*64),
                ("cases.repair.prior_sha256", report["cases"]["saved"]["after_sha256"])):
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                changed = copy.deepcopy(report)
                *parts, key = field.split(".")
                current = changed
                for part in parts:
                    current = current[part]
                current[key] = wrong
                power.check_result(changed, control)

    def test_standby_regions(self):
        frames = {}
        bolt = 80*1272 + 1050
        for i in range(6):
            image = bytearray(1272*1696)
            image[bolt] = int(i == 2)
            image[1250*1272] = max(1, i)
            image[1320*1272] = int(i != 0)
            frames[i] = bytes(image)
        power._visual(frames)
        for i, offset, value in ((5, bolt, 1), (2, bolt, 0), (4, 1250*1272, 2),
                                 (3, 1320*1272, 0), (2, 300*1272, 100), (1, 0, 1)):
            with self.subTest(index=i, offset=offset), self.assertRaises(RuntimeError):
                image = bytearray(frames[i])
                image[offset] = value
                power._visual({**frames, i: bytes(image)})

    def test_private_model_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            chip = folder / "src" / build_power.CHIP
            chip.parent.mkdir(parents=True)
            chip.write_text('static void bd71828_init(Object *obj)\n    object_property_add_bool(obj, "power-button",')
            digest = hashlib.sha256(chip.read_bytes()).hexdigest()
            with patch.object(build_power.build_save, "prepare", return_value=folder / "build"):
                with self.assertRaises(ValueError):
                    build_power.prepare(folder, folder)
                self.assertFalse(chip.with_name("zero-power.inc").exists())
                with patch.object(build_power, "EXPECTED", digest):
                    build_power.prepare(folder, folder)
                    self.assertEqual(chip.read_text().count('"zero-sample"'), 1)
                    self.assertEqual(chip.with_name("zero-power.inc").read_bytes(),
                                     Path(build_power.__file__).with_name("zero-power.inc").read_bytes())
                    with self.assertRaises(ValueError):
                        build_power.prepare(folder, folder)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_POWER_RETURN") == "1" and os.environ.get("ZERO_POWER_QEMU"),
                         "needs the private Bellatrix4 build and local stock inputs")
    def test_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            images = Path(tmp) / "screens"
            result = power.run(os.environ["ZERO_POWER_QEMU"], images)
            self.assertEqual(result["cover_restores"], 20)
            self.assertEqual({p.name for p in images.iterdir()}, {f"power-{s}.png" for s in power.LABELS})


if __name__ == "__main__":
    unittest.main()
