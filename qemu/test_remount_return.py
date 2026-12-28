"""Offline coverage for an early ext4 interruption and its later control."""
import copy
import json
import os
import unittest
from unittest.mock import Mock, patch

from stock.arm32 import ext_samples
from stock.arm32.test_user_superblock import change

from . import remount_return as trial
from .test_guest_return import EVENT, ZERO, LINUX

BEGIN = LINUX.replace(b"8.00 MiB", b"4.00 MiB")
HEADER = trial.stock.LOOP + b"\n"
STORE = trial.USER + b"\n"
END = trial.stock.MOUNT + b"\n"
RECOVERY = b"[   3.10985] " + trial.COMPLETE + b"\n"
FULL = BEGIN + HEADER + STORE + END
HOST = {"event": "RESET", "data": {"guest": False, "reason": "host-qmp-system-reset"}}


class TwoStarts(unittest.TestCase):
    def test_milestones(self):
        for early in (True, False):
            first = ZERO + (BEGIN + HEADER if early else FULL)
            second = BEGIN + (RECOVERY if early else b"") + HEADER + STORE + END
            before = trial._serial(first, first=True, early=early)
            after = trial._serial(second, first=False, early=early)
            self.assertIs(before["dm0_mounted"], not early)
            self.assertIs(after["dm0_mounted"], True)
            self.assertEqual(before["user_store"], "mounted")
            for bad in (first + RECOVERY, first.replace(HEADER, RECOVERY + HEADER),
                        first.replace(HEADER, b""), second, first + b"EXT4-fs (loop0): Remounting filesystem read-only"):
                with self.assertRaises(RuntimeError):
                    trial._serial(bad, first=True, early=early)
            for bad in (first, second + RECOVERY, second + b"PASS ARM32", second.replace(STORE, b""),
                        second.replace(STORE, STORE*2), second.replace(END, b""), second + b"I/O error on dev dm-0",
                        second.replace(HEADER, HEADER + RECOVERY), second.replace(b"4.00 MiB", b"8.00 MiB")):
                with self.assertRaises(RuntimeError):
                    trial._serial(bad, first=False, early=early)
            with self.assertRaises(RuntimeError):
                trial._serial(second, first=False, early=not early)
            with self.assertRaises(RuntimeError):
                trial._serial(first, first=True, early=not early)

    def test_recovery_message_is_scoped_to_loop_and_boot(self):
        for bad in (RECOVERY + FULL, FULL + RECOVERY, BEGIN + HEADER + RECOVERY + STORE + END,
                    BEGIN + RECOVERY*2 + HEADER + STORE + END,
                    BEGIN + RECOVERY.replace(b"loop0", b"dm-0") + HEADER + STORE + END,
                    BEGIN + RECOVERY.replace(b"complete", b"complete with errors") + HEADER + STORE + END):
            with self.assertRaises(RuntimeError):
                trial._serial(bad, first=False, early=True)

    def test_checksum_identity_recovery_bit_and_sample(self):
        primary = ext_samples.sample("archive")
        def block(h):
            return bytes(1024) + h + bytes(2048)

        sample = b"book".ljust(4096, b"\0")
        clean = block(primary)
        pending = change(primary, 96, int.from_bytes(primary[96:100], "little") | 4)
        self.assertIs(trial._state(clean, clean, sample, sample), False)
        self.assertIs(trial._state(clean, block(pending), sample, sample), True)
        for changed in (clean[:-1], block(change(primary, 96, 0x102C6, recalc=False)),
                        block(change(primary, 404, 1)), block(ext_samples.sample("archive")),
                        b"x" + clean[1:], clean[:-1]+b"x"):
            with self.assertRaises((ValueError, RuntimeError)):
                trial._state(clean, changed, sample, sample)
        for other in (b"", bytes(4096), sample[:-1]):
            with self.assertRaises(RuntimeError):
                trial._state(clean, clean, sample, other)

    def test_private_socket_on_stopped_card_and_cleanup_on_error(self):
        mon = Mock()
        card = ("overlay", "file", "base")
        mon.checkpoint.return_value = card
        with patch.object(trial, "_read_block", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            trial._inspect(mon, None, card, (8, 99, None, None), "paused")
        start, export, stop = mon.command.call_args_list
        self.assertEqual(start.args, ("nbd-server-start",))
        self.assertEqual(start.kwargs["addr"], {"type": "unix", "data": {"path": "inspection.sock"}})
        self.assertEqual(export.args, ("block-export-add",))
        self.assertIs(export.kwargs["writable"], False)
        self.assertEqual(export.kwargs["node-name"], card[0])
        self.assertEqual(stop.args, ("nbd-server-stop",))
        mon.reset_mock()
        mon.checkpoint.return_value = ("other", "file", "base")
        with self.assertRaises(RuntimeError):
            trial._inspect(mon, None, card, (8, 99, None, None), "prelaunch")
        mon.command.assert_not_called()
        for invalid in (-1, True, trial.user_fixture.BLOCKS):
            with self.assertRaises(ValueError):
                trial._read_block(None, invalid)

    def test_reset_sources_and_overlay(self):
        mon = object.__new__(trial.Monitor)
        mon.resets = 0
        mon.armed = True
        with self.assertRaises(RuntimeError):
            mon.interrupt("card")
        with self.assertRaises(RuntimeError):
            mon.command("system_reset")
        with self.assertRaises(RuntimeError):
            mon.event(HOST)
        mon.event(EVENT)
        with self.assertRaises(RuntimeError):
            mon.event(HOST)
        with patch.object(mon, "checkpoint", return_value="changed"), self.assertRaises(RuntimeError):
            mon.interrupt("card")
        with patch.object(mon, "checkpoint", return_value="card"), \
                patch.object(trial.warm.Monitor, "command", side_effect=lambda instance, cmd: instance.event(HOST)) as request:
            mon.interrupt("card")
            request.assert_called_once_with(mon, "system_reset")
        self.assertEqual(mon.resets, 2)
        with self.assertRaises(RuntimeError):
            mon.interrupt("card")
        for event in (HOST, EVENT):
            with self.assertRaises(RuntimeError):
                mon.event(event)

    def test_second_reset_cannot_change_card(self):
        for event in (HOST, EVENT):
            mon = object.__new__(trial.Monitor)
            mon.resets = 1
            with patch.object(mon, "checkpoint", side_effect=["card", "other"]), \
                    patch.object(trial.warm.Monitor, "command", side_effect=lambda instance, cmd: instance.event(event)), \
                    self.assertRaises(RuntimeError):
                mon.interrupt("card")

    def test_saved_report(self):
        docs = trial.ROOT / "docs"
        report = json.loads((docs / "remount-return.json").read_bytes())
        guest = json.loads((docs / "guest-return.json").read_bytes())
        stock = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(report, guest, stock)
        for path, bad in (
                ("hardware_ready", True), ("temporary_boot", "verified"), ("recovery", "verified"),
                ("transaction_replay_verified", True), ("physical_power_loss_verified", True),
                ("menu.requires_running_linux", False), ("menu.independent_restore_verified", True),
                ("cases.user_mount.menu_after_init", [True, False]),
                ("verified_backup_bytes", 8192), ("reader_sha256", "f"*64),
                ("cases.user_mount.first.dm0_mounted", True), ("cases.user_mount.first.p8_read_after_entry", True),
                ("cases.user_mount.guest_resets", 0), ("cases.user_mount.host_resets", 2),
                ("cases.user_mount.same_overlay", False), ("cases.user_mount.recovery_completed", [False, False]),
                ("cases.user_mount.recovery_flags", [True, False, False]),
                ("cases.user_mount.host_inspection_bytes", 12288), ("cases.user_mount.host_inspection_reads", 3),
                ("cases.user_mount.same_header_across_reset", False),
                ("cases.user_mount.io.guest_block_reads", 1), ("cases.user_mount.io.msdc_mmio", 1),
                ("cases.user_mount.sample_block_unchanged", False), ("cases.user_mount.initial_journal_clean", False),
                ("cases.user_mount.write_bytes", [4096, 4096]), ("cases.user_mount.journal_header_reads", [0, 1]),
                ("cases.user_mount.journal_header_writes", [1, 3]), ("cases.user_mount.superblock_writes", [1, 0]),
                ("cases.system_mount.first.dm0_mounted", False), ("cases.system_mount.second.base_unchanged", False),
                ("cases.system_mount.second.overlay_write_partitions", [8, 10]),
                ("cases.system_mount.io.guest_block_writes", 1), ("cases.system_mount.writes", [8, 1]),
                ("cases.system_mount.recovery_flags", [True, True, False]),
                ("cases.system_mount.recovery_completed", [False, True]),
                ("cases.system_mount.boot_model.boot_area_bytes", 8 << 20)):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                changed = copy.deepcopy(report)
                target = changed
                *fields, key = path.split(".")
                for field in fields:
                    target = target[field]
                target[key] = bad
                trial.check_result(changed, guest, stock)

    @unittest.skipUnless(os.getenv("ZERO_TEST_REMOUNT") == "1" and os.getenv("ZERO_CAPACITY_QEMU"),
                         "needs generated media, archived Linux and the local 4 MiB model")
    def test_emulator(self):
        trial.run(os.environ["ZERO_CAPACITY_QEMU"])
