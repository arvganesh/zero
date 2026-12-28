"""Require positive timeout and startup evidence without access to hardware."""
import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from . import build_watch, watch_mailbox, watch_return as trial


ROOT = Path(__file__).resolve().parents[1]
EXPIRE = {"event": "WATCHDOG", "data": {"action": "reset"}}
RESET = {"event": "RESET", "data": {"guest": True, "reason": "guest-reset"}}
FIRST = dict(zip(trial.COUNTERS, (1, 1, 0, 0, 5, 5, 0, 5)), pending=True)
DUE = 1_000_000_005
SECOND = dict(zip(trial.COUNTERS, (2, 1, 0, 1, 5, DUE+5, DUE, DUE+8)), pending=False)


class Protocol(unittest.TestCase):
    def test_guest_rust_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "boot-ack"
            subprocess.run(["rustc", "--test", "--edition", "2024", "-Dwarnings", "src/bin/boot_ack.rs",
                            "-o", exe], cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_little_endian_challenge(self):
        self.assertEqual(trial.SLOT, 0x6400200)
        for sequence in (1, 0x105afc70, 0xfffffffe):
            first = trial._words(sequence)
            committed = trial._words(sequence, True)
            self.assertEqual(first[16:], bytes(16))
            self.assertEqual(first[:16], committed[:16])
            self.assertEqual(committed[:4], b"ZERQ")
            self.assertEqual(committed[-4:], b"ZRDY")
            words = struct.unpack("<8I", committed)
            self.assertEqual(words[2], words[4])
            for i in range(0, 8, 2):
                self.assertEqual(words[i] ^ words[i+1], 0xffffffff)
        for sequence in (-1, 0, 0xffffffff, 1 << 32):
            with self.assertRaises(ValueError):
                trial._words(sequence)

    def test_wait_pc_differs_from_busy_loop_after_possible_wake(self):
        data = b"ABCDEF" + bytes(range(20))
        segment = dict(offset=6, file_size=20, start=0x46008000)
        args = dict(segments=[segment]), data, b"tree", "iomem", b"books"
        _, wait, _, _ = trial._fixture(args, "waiting")
        _, busy, _, _ = trial._fixture(args, "stalled")
        self.assertEqual(wait[6:18], struct.pack("<III", 0xe320f003, 0xe320f000, 0xeafffffe))
        self.assertEqual(wait[:6] + wait[18:], data[:6] + data[18:])
        self.assertEqual(busy[6:10], wait[14:18])
        for change in (dict(start=0), dict(offset=-1), dict(file_size=11), dict(offset=20)):
            with self.assertRaises(ValueError):
                trial._fixture((dict(segments=[segment | change]), *args[1:]), "waiting")

    def test_event_order_and_reset_origin(self):
        def monitor():
            mon = trial.Monitor.__new__(trial.Monitor)
            mon.resets = 0
            mon.armed = mon.expect_watchdog = True
            return mon
        mon = monitor()
        mon.event(EXPIRE)
        mon.event(RESET)
        self.assertEqual((mon.resets, mon.watchdogs), (1, 1))
        with self.assertRaises(RuntimeError):
            mon.command("system_reset")
        for events in ([RESET], [dict(EXPIRE, data={"action": "pause"})], [EXPIRE, EXPIRE],
                       [EXPIRE, RESET, RESET], [EXPIRE, RESET, EXPIRE],
                       [EXPIRE, dict(RESET, data={"guest": False, "reason": "host-qmp-system-reset"})]):
            mon = monitor()
            with self.assertRaises(RuntimeError):
                for event in events:
                    mon.event(event)
        for change in ("armed", "expect_watchdog"):
            mon = monitor()
            setattr(mon, change, False)
            with self.assertRaises(RuntimeError):
                mon.event(EXPIRE)

    def test_lifecycle(self):
        mounted = SECOND | {"now-ns": DUE+10**10}
        self.assertEqual(trial._lifecycle("waiting", FIRST, SECOND, mounted)["expirations"], 1)
        for change in (dict(resets=2), dict(arms=0), dict(acks=1), dict(expirations=1),
                       {"decision-ns": 1}, {"now-ns": 7}, dict(pending=False)):
            with self.assertRaises(RuntimeError):
                trial._initial(FIRST | change)
        for change in (dict(arms=2), dict(resets=3), dict(pending=True), dict(acks=1),
                       dict(expirations=0), {"decision-ns": DUE-1}, {"reset-ns": DUE-1},
                       {"now-ns": DUE-1}, {"start-ns": 6}):
            with self.assertRaises(RuntimeError):
                trial._lifecycle("stalled", FIRST, SECOND | change, mounted | change)
            with self.assertRaises(RuntimeError):
                trial._lifecycle("stalled", FIRST, SECOND, mounted | change)

    def test_early_return_never_rearms(self):
        early = SECOND | {"decision-ns": 0, "expirations": 0}
        self.assertIsNone(trial._lifecycle("early", FIRST, early, early)["decision_elapsed_ns"])
        for change in (dict(arms=2), dict(pending=True), {"decision-ns": DUE-1},
                       {"reset-ns": 10**10+5, "now-ns": 10**10+10}):
            with self.assertRaises(RuntimeError):
                trial._lifecycle("early", FIRST, early | change, early | change)


class Build(unittest.TestCase):
    def test_requires_known_board_and_copies_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            source = root / "input"
            board = source / build_watch.BOARD
            board.parent.mkdir(parents=True)
            text = '#include "system/tcg.h"\n    bellatrix4_load_firmware(bms, machine);\n'
            text += build_watch.MAILBOX + "\n"
            board.write_text(text)
            with self.assertRaises(ValueError):
                build_watch.prepare(source, root / "other")
            digest = hashlib.sha256(text.encode()).hexdigest()
            with patch.object(build_watch, "EXPECTED", {build_watch.BOARD: digest}):
                with self.assertRaises(ValueError):
                    build_watch.prepare(source, source / "bad")
                link = source / "escape"
                link.symlink_to(root)
                with self.assertRaises(ValueError):
                    build_watch.prepare(source, root / "bad")
                link.unlink()
                where = build_watch.prepare(source, root / "ok")
                copied = where.parent / "src" / build_watch.BOARD
                self.assertIn("zero_watch_attach(machine)", copied.read_text())
                self.assertIn(build_watch.MONOCHROME, copied.read_text())
                self.assertNotIn(build_watch.MAILBOX, copied.read_text())
                self.assertEqual(copied.read_text().count("MT8113_HWTCON_CFA_MAILBOX_ADDR"), 1)
                self.assertTrue(copied.with_name("zero-watch.inc").is_file())
                self.assertIn("--disable-download", build_watch.FLAGS)
                self.assertEqual(board.read_text(), text)
                self.assertFalse(board.with_name("zero-watch.inc").exists())


class Report(unittest.TestCase):
    def test_mutations(self):
        data = json.loads((ROOT / "docs/boot-watch.json").read_bytes())
        control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial.check_result(data, control)
        for key, value in [("host_resets", 1), ("hardware_ready", True), ("synthetic", False),
                           ("cases.stalled.guest_resets", 2), ("cases.waiting.observed.pc", 0x46008000),
                           ("cases.refused.observed.rejection", 2), ("cases.stale.timer.accepted", 1),
                           ("cases.missing.watchdog_events", 0), ("cases.stalled.io.guest_block_writes", 1),
                           ("cases.stale.trial_sha256", data["control_sha256"]),
                           ("cases.ready.frames", 2), ("cases.early.timer.decision_elapsed_ns", 1),
                           ("cases.early.timer.arms", 2), ("cases.waiting.timer.pending_after_reset", True),
                           ("cases.ready.stock.base_unchanged", False), ("cases.ready.io.msdc_mmio", 7)]:
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                row = bad = copy.deepcopy(data)
                *parents, field = key.split(".")
                for part in parents:
                    row = row[part]
                row[field] = value
                trial.check_result(bad, control)


@unittest.skipUnless(os.getenv("ZERO_TEST_WATCH") == "1" and os.getenv("ZERO_WATCH_QEMU"),
                     "needs the isolated virtual timer model")
class Emulator(unittest.TestCase):
    def test_all_mailbox_bits(self):
        result = watch_mailbox.run(os.environ["ZERO_WATCH_QEMU"])
        self.assertEqual(result["single_bit_errors_expired"], 256)

    def test_all_boot_cases(self):
        result = trial.run(os.environ["ZERO_WATCH_QEMU"])
        expected = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())
        trial.check_result(result, expected["stock_geometry"]["ext4"])


if __name__ == "__main__":
    unittest.main()
