"""Check the two-disk simulator contract and saved evidence offline."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import build_save, build_watch, save_return as save


def devices():
    media = dict(drv="raw", ro=False, active=True, file="/dev/fdset/1", cache={"no-flush": False},
                 image={"virtual-size": 33280}, **{"node-name": "file1", "backing_file_depth": 0})
    base = {"filename": "synthetic.raw", "virtual-size": save.stock.SIZE, "format": "raw"}
    overlay = {"format": "qcow2", "virtual-size": save.stock.SIZE, "backing-image": base}
    card = dict(active=True, ro=False, drv="qcow2", image=overlay, file="overlay",
                backing_file_depth=1, backing_file="synthetic.raw", **{"node-name": "file2"})
    return [dict(qdev="/machine/journal", inserted=media), dict(device="sd0", inserted=card)]


class Isolation(unittest.TestCase):
    def test_independent_media(self):
        mon = object.__new__(save.Monitor)
        pair = devices()
        self.assertEqual(mon._media(pair), (("file2", "overlay", "synthetic.raw"), "file1"))
        self.assertEqual(mon._media(pair[::-1]), mon._media(pair))
        for bad in [[], pair[:1], pair[1:], pair * 2, pair + [pair[0]]]:
            with self.assertRaises(RuntimeError):
                mon._media(bad)
        for changes in ({"node-name": "file2"}, {"cache": {"no-flush": True}},
                        {"active": False}, {"ro": True}, {"backing_file_depth": 1},
                        {"image": {"virtual-size": 33280, "backing-image": {}}},
                        {"image": {"virtual-size": 32768}}, {"file": "journal.nvm"}, {"drv": "qcow2"}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                altered = devices()
                altered[0]["inserted"].update(changes)
                mon._media(altered)
        with self.assertRaises(RuntimeError):
            save.warm.Monitor._media(mon, pair)

    def test_unavailable_on_restart_with_totals_intact(self):
        mon = object.__new__(save.Monitor)
        ops = [(0, 1), (1, 1), (0, 2)]
        state = dict(available=False, resets=2, reads=2, writes=1, flushes=1)
        mon.command = lambda cmd, **args: state[args["property"]]
        self.assertEqual(mon.journal(retired=True, ops=ops), state)
        for key, value in (("available", True), ("resets", 1), ("reads", 3), ("writes", 2), ("flushes", 0)):
            with self.subTest(key=key), patch.dict(state, {key: value}), self.assertRaises(RuntimeError):
                mon.journal(retired=True, ops=ops)

    def test_torn_write_does_not_change_header_or_recoverable_slot(self):
        image = bytes([99]) * 33280
        block = bytes([42]) * 512
        self.assertEqual(save._replace(image, 4, block, 64), image[:1024] + block[:64] + image[1088:])
        self.assertEqual(save._replace(image, 5, block, 512), image[:512] + block + image[1024:])
        for invalid in (0, 1, 63, 65, 511, 513):
            with self.assertRaises(ValueError):
                save._replace(image, 4, block, invalid)

    def test_board_isolation_and_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "input"
            board = source / build_watch.BOARD
            board.parent.mkdir(parents=True)
            text = '#include "system/tcg.h"\n    bellatrix4_load_firmware(bms, machine);\n'
            text += build_watch.MAILBOX + "\n"
            board.write_text(text)
            known = {build_watch.BOARD: hashlib.sha256(text.encode()).hexdigest()}
            with patch.object(build_watch, "EXPECTED", known):
                build = build_save.prepare(source, root / "isolated")
            self.assertEqual(text, board.read_text())
            generated = build.parent / "src" / build_watch.BOARD
            self.assertIn("zero_journal_attach(machine);", generated.read_text())
            self.assertFalse(board.with_name("amaro-journal.inc").exists())
            device = generated.with_name("amaro-journal.inc").read_text()
            self.assertIn("memory_region_set_enabled(&s->mmio, false);", device)
            self.assertIn("blk_flush(s->blk)", device)
            self.assertNotIn("static void amaro_setup(", device)
            for broken in ("", device, build_save.SOURCE.read_text() * 2):
                with self.assertRaises(ValueError):
                    build_save._device(broken)


class Report(unittest.TestCase):
    def test_reject_missing_evidence_or_crossed_state(self):
        report = json.loads((save.ROOT / "docs/save-return.json").read_bytes())
        control = json.loads((save.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        save.check_result(report, control)
        for field, value in (
                ("physical_power_loss_verified", True), ("hardware_ready", True), ("host_resets", 1),
                ("recovery", "verified"), ("verified_backup_bytes", 512),
                ("cases.saved.journal.flushes", 0), ("cases.saved.journal.reads", 0),
                ("cases.saved.io.guest_block_writes", 1), ("cases.saved.journal.available", True),
                ("cases.torn.initial_generation", 2), ("cases.torn.final_generation", 4),
                ("cases.torn.io.journal_torn", False), ("cases.torn.io.journal_write_bytes", 512),
                ("cases.torn.prior_sha256", "0"*64), ("cases.torn.watchdog_events", 0),
                ("cases.torn.freeze", None), ("cases.saved.freeze.samples", 0),
                ("cases.repair.marked_frame", "0"*64), ("cases.repair.armed_after_reset", True),
                ("cases.repair.journal.resets", 1), ("cases.repair.frames", 4),
                ("cases.repair.prior_sha256", report["cases"]["saved"]["after_sha256"]),
                ("cases.repair.trial_sha256", report["fixture_sha256"]),
                ("cases.reopen.io.journal_writes", 1), ("cases.reopen.after_sha256", "0"*64),
                ("cases.reopen.stock.base_unchanged", False), ("cases.reopen.final_generation", 4)):
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                row = changed = copy.deepcopy(report)
                *path, key = field.split(".")
                for part in path:
                    row = row[part]
                row[key] = value
                save.check_result(changed, control)


@unittest.skipUnless(os.getenv("ZERO_TEST_SAVE") == "1" and os.getenv("ZERO_SAVE_QEMU"),
                     "requires combined model and archived inputs")
class Emulator(unittest.TestCase):
    def test_recovery(self):
        report = save.run(os.environ["ZERO_SAVE_QEMU"])
        self.assertEqual(report["cases"]["reopen"]["final_generation"], 5)
        self.assertIs(report["hardware_ready"], False)


if __name__ == "__main__":
    unittest.main()
