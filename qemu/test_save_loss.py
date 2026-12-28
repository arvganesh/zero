"""Generated failures and checks on the recorded five reader launches."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import save_loss as trial


class StorageLoss(unittest.TestCase):
    def test_status_regions(self):
        base = bytes(20)
        self.assertEqual(trial._changes(base, base[:7]+b"A"+base[8:], (2, 1, 1, 1), stride=5), 1)
        for pos in range(20):
            if pos == 7:
                continue
            with self.subTest(offset=pos), self.assertRaises(RuntimeError):
                trial._changes(base, base[:pos]+b"A"+base[pos+1:], (2, 1, 1, 1), stride=5)
        with self.assertRaises(RuntimeError):
            trial._changes(base, base, (0, 0, 5, 4), stride=5)
        with self.assertRaises(RuntimeError):
            trial._region(base, 0, 0, 5, 4)

    def test_denied_write_counters(self):
        monitor = object.__new__(trial.save.Monitor)
        ops = trial.cold_trial._ops(3, [4], "fail")
        data = dict(reads=8, writes=1, available=False, flushes=0, resets=2)
        with patch.object(trial.save.cold_trial, "_counter", side_effect=lambda cmd, key: data[key]):
            self.assertEqual(monitor.journal(retired=True, ops=ops, denied=True), data)
            for bad in (ops[:-1], ops + ops[-1:], ops[::-1], []):
                with self.assertRaises(RuntimeError):
                    monitor.journal(retired=True, ops=bad, denied=True)
            with self.assertRaises(RuntimeError):
                monitor.journal(retired=True, ops=ops)
            data["flushes"] = 1
            with self.assertRaises(RuntimeError):
                monitor.journal(retired=True, ops=ops, denied=True)

    def test_report(self):
        docs = trial.save.ROOT / "docs"
        report = json.loads((docs / "save-loss.json").read_bytes())
        reference = json.loads((docs / "standby-return.json").read_bytes())
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(report, control, reference)
        for key, value in (
                ("hardware_ready", True), ("physical_power_loss_verified", True), ("verified_backup_bytes", 512),
                ("temporary_boot", "verified"), ("host_resets", 1), ("journal_unchanged", False),
                ("final_generation", 4), ("cold_launches", 4), ("caption_pixels", 0), ("prompt_pixels", 0),
                ("cases.absent.io.journal_header_reads", 1), ("cases.absent.journal", {}),
                ("cases.unbound.io.journal_identity_probes", 1), ("cases.unbound.io.guest_block_reads", 1),
                ("cases.foreign.io.journal_reads", 1), ("cases.foreign.io.journal_identity_probes", 2),
                ("cases.foreign.journal.resets", 1), ("cases.foreign.page_sha256", "e"*64),
                ("cases.denied.io.journal_write_bytes", 1), ("cases.denied.journal.flushes", 1),
                ("cases.denied.journal.writes", 0), ("cases.denied.io.journal_writes", 0),
                ("cases.denied.io.journal_torn", True), ("cases.denied.io.snapshot_setup_writes", 3),
                ("cases.denied.io.pmic_writes", 1), ("cases.denied.io.checks_while_charging", 1),
                ("cases.denied.armed_after_reset", True), ("cases.denied.last_check_ns", 1),
                ("cases.denied.io.msdc_mmio", 1), ("cases.denied.frames", 13),
                ("cases.denied.dialog_sha256", report["cases"]["reopen"]["dialog_sha256"]),
                ("cases.reopen.page_sha256", report["cases"]["denied"]["page_sha256"]),
                ("cases.reopen.io.charger_history", [0]*3), ("cases.reopen.io.cover_restores", 2),
                ("cases.reopen.io.touch_transfers", 0), ("cases.reopen.io.standby_sha256.charging", "a"*64),
                ("cases.reopen.stock.base_unchanged", False), ("cases.reopen.stock.dm0_mounted", False),
                ("cases.reopen.stock_observed_ns", 0), ("cases.reopen.guest_resets", 2),
                ("cases.reopen.watchdog_events", 1), ("cases.reopen.linux_boot_areas", [8<<20]*2)):
            with self.subTest(field=key), self.assertRaises(RuntimeError):
                changed = copy.deepcopy(report)
                target = changed
                *fields, last = key.split(".")
                for field in fields:
                    target = target[field]
                target[last] = value
                trial.check_result(changed, control, reference)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_SAVE_LOSS") == "1" and os.environ.get("ZERO_CAPACITY_QEMU"),
                         "requires the local 4 MiB emulator and archived inputs")
    def test_emulator(self):
        trial.run(os.environ["ZERO_CAPACITY_QEMU"], verbose=True)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_SAVE_LOSS") == "1" and os.environ.get("ZERO_CAPACITY_QEMU"),
                         "requires the local 4 MiB emulator and archived inputs")
    def test_expected_controller_missing_at_start(self):
        # Keep the shelf binding even though the machine omits the controller.
        # The trace reports device callbacks, not CPU loads to unmapped memory.
        trial.stock.layout.audit(stock_report=None, partition_report=None)
        binary = Path(os.environ["ZERO_CAPACITY_QEMU"]).resolve(strict=True)
        inputs = trial.cold._reader(live_power=True)
        shelves, image, fourth = trial._shelves(inputs[-1])
        bound = shelves["reopen"]
        self.assertNotEqual(bound, shelves["absent"])
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp).resolve() / "unused"
            row, page, dialog = trial._case(binary, missing, (*inputs[:-1], bound),
                                            "absent", bound, image, fourth)
            self.assertFalse(missing.exists())
        docs = trial.save.ROOT / "docs"
        report = json.loads((docs / "save-loss.json").read_bytes())
        baseline = report["cases"]["absent"]
        row["dialog_sha256"] = hashlib.sha256(trial._region(dialog, 140, 558, 992, 580)).hexdigest()
        self.assertEqual(row["page_sha256"], hashlib.sha256(page).hexdigest())
        self.assertEqual(row["page_sha256"], baseline["page_sha256"])
        self.assertEqual(row["dialog_sha256"], baseline["dialog_sha256"])
        report["cases"]["absent"] = row
        control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        reference = json.loads((docs / "standby-return.json").read_bytes())
        trial.check_result(report, control, reference)
