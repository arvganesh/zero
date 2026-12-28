"""Keep the local rehearsal separate from the hardware decision."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from qemu import readiness as check


class Rehearsal(unittest.TestCase):
    def test_layout_conflict(self):
        inventory = check.partition_check()
        self.assertEqual(inventory["physical_count"], 10)
        self.assertFalse(inventory["compatible"])
        self.assertEqual(inventory["overlap_bytes"]["boot container"], {8: 4 << 20})

        self.assertEqual(inventory["overflow_bytes"], 1_421_869_056)
        self.assertFalse(inventory["full_image"]["fits_capacity"])
        self.assertEqual(set(inventory["full_image"]["overlap_bytes"]), set(range(1, 11)))
        self.assertFalse(inventory["writable_space_verified"])

    def test_no_capture(self):
        with patch.object(check.readiness_hw, "report", return_value={"capture": "missing"}):
            report = check.assess()
        self.assertFalse(report["hardware_ready"])
        self.assertEqual(report["backups"]["numbered_partitions_verified"], [])
        self.assertEqual(report["backups"]["user_area_verified_bytes"], 0)
        self.assertEqual(report["recovery"], "unverified")
        self.assertEqual(report["temporary_boot"], "unverified")
        self.assertEqual(report["simulation"], "not run")
        self.assertEqual(report["translated_display"], "not run")
        self.assertEqual(report["watchdog_evidence"], "not run")
        self.assertEqual(report["front_light_map"], "not run")
        self.assertEqual(report["panel_power"], "not run")
        self.assertEqual(report["wrot_trial"], "not run")
        self.assertEqual(report["front_light"], "not run")
        self.assertEqual(report["connector_map"], "not run")
        self.assertEqual(report["cable_trial"], "not run")
        self.assertEqual(report["boot_once"], "not run")
        self.assertEqual(report["storage_trial"], "not run")
        self.assertEqual(report["stock_geometry"], "not run")
        self.assertEqual(report["stock_return"], "not run")
        self.assertEqual(report["reassembly"], "not run")
        self.assertEqual(report["usb_map"], "not run")
        self.assertEqual(report["usb_books"], "not run")
        self.assertEqual(report["usb_live"], "not run")
        self.assertEqual(report["usb_fault"], "not run")
        self.assertEqual(report["backups"]["user_area"]["integrity"], "not supplied")
        self.assertEqual(report["backups"]["user_area"]["missing_bytes"], 15_758_000_128)
        self.assertEqual(report["journal"], "not run")
        self.assertEqual(report["journal_commit"], "not run")
        self.assertEqual(report["terminal_faults"], "not run")
        self.assertEqual(report["return_trial"], "not run")
        self.assertEqual(report["high_ram"], "not run")
        self.assertEqual(report["slot_restore"], "not run")
        self.assertEqual(report["retained_progress"], "not run")
        self.assertEqual(report["cold_progress"], "not run")
        self.assertEqual(report["user_store"], "not run")
        self.assertEqual(report["user_mount"], "not run")
        self.assertEqual(report["panel_trial"], "not run")
        self.assertEqual(report["decision"], "DO NOT FLASH")

    def test_recovery_requires_explicit_model_and_excludes_device_claims(self):
        from qemu import stock_geometry, reassembly_trial
        with self.assertRaises(ValueError):
            check.recovery_checks(stock_geometry=True)
        nominal = dict(simulation="passed", hardware_ready=False, recovery="unverified",
                       synthetic=True, verified_backup_bytes=0)
        with patch.object(stock_geometry, "run", return_value=nominal) as stock, \
                patch.object(reassembly_trial, "run", return_value=nominal) as replay:
            check.recovery_checks(bellatrix_qemu="example")
            stock.assert_not_called()
            replay.assert_not_called()
            report = check.recovery_checks(stock_geometry=True, reassembly=True, bellatrix_qemu="example")
            self.assertEqual(report, {"reassembly": nominal, "stock_geometry": nominal})
            stock.assert_called_once_with("example")
            replay.assert_called_once_with()
            for field, value in (("synthetic", False), ("verified_backup_bytes", 1),
                                 ("hardware_ready", True), ("recovery", "verified"),
                                 ("simulation", "not run")):
                replay.return_value = {**nominal, field: value}
                with self.assertRaises(RuntimeError):
                    check.recovery_checks(reassembly=True)

    def test_requested_stock_return_must_run(self):
        with self.assertRaisesRegex(ValueError, "bellatrix-qemu"):
            check.assess(stock_return=True)
        with patch.object(check.readiness_hw, "report", return_value={"capture": "missing"}):
            with self.assertRaisesRegex(ValueError, "matched AO5"):
                check.assess(stock_return=True, bellatrix_qemu="example")

    def test_incomplete_boot(self):
        incomplete = subprocess.CompletedProcess([], 0, stdout=b"PASS ROM eMMC FIT ARM32 AO5 DTB\nDONE micro\n")
        with patch.object(subprocess, "run", return_value=incomplete), self.assertRaises(RuntimeError):
            check.boot(["qemu"])

    def test_failed_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "room.raw"
            check.book_image.create(card, fit=bytes(512), records=[(0, b"test")])
            args = ["qemu", "-bios", "test", *check.book_image.drive(card)]
            outcomes = ["read, sleep, wake, exit", "rejected", "timeout"]
            with patch.object(check, "boot", side_effect=outcomes), self.assertRaisesRegex(
                    RuntimeError, "Snapshot recovery failed"):
                check.rehearse(Path(tmp), args)
