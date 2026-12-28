"""Generated joint display and journal traces. No physical device."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from . import cold_trial, panel_journal as trial
from .test_save_trace import (FRAME, INITIAL, INPUT, ONE, TWO, THREE, RESET, EXPIRED,
                              trace, pair, write, block)
from .test_wrot_trial import REPLAY, frame, event


class PanelJournal(unittest.TestCase):
    def test_rejected_page_after_durable_bookmark(self):
        journal = (pair() * 2 + write(0, ONE) + pair(ONE) * 2 + write(1, TWO)
                   + pair(ONE, TWO) * 2 + write(0, THREE) + pair(THREE, TWO))
        scans = b"".join(frame() * 4)
        stale = b"".join(REPLAY)
        args = True, cold_trial._ops(1, [1, 2, 3], None), INITIAL, [ONE, TWO, THREE]

        def check(events):
            return trial._trace(trace(events).replace(FRAME, scans, 1), *args)

        io, _ = check(journal + stale)
        self.assertEqual(io["journal_write_bytes"], 1536)
        for bad in (journal, journal + stale + block(512), journal + stale + write(1, THREE),
                    journal + stale + event(0x14006000, 7), stale + journal,
                    journal.replace(write(1, TWO), b"") + stale):
            with self.assertRaises((ValueError, RuntimeError)):
                check(bad)

    def test_reopen_has_no_writes(self):
        raw = trace(pair(THREE, TWO), reset=RESET).replace(FRAME, b"".join(frame() * 5), 1)
        args = False, cold_trial._ops(1, [], None), INPUT, []
        io, _ = trial._trace(raw, *args)
        self.assertEqual(io["journal_write_bytes"], 0)
        for bad in (EXPIRED, write(0, ONE) + RESET, b"".join(REPLAY) + RESET):
            with self.assertRaises((ValueError, RuntimeError)):
                trial._trace(raw.replace(RESET, bad), *args)

    def test_console_boundaries(self):
        fault = trial.panel_watch.FAULT
        before = (b"PASS ARM32 SVC\n" +
                  b"".join(f"JOURNAL durable book=1 generation={g}\n".encode() for g in (1, 2, 3))
                  + b"ROOM Read page=2 size=1 dark=false marks=1 x\n" + fault)
        linux = b"U-Boot\n" + trial.stock.LOOP + b"\n" + trial.stock.MOUNT
        with patch.object(trial.stock, "_serial", return_value=True) as parse:
            self.assertTrue(trial._split(before, before + linux, True))
            parse.assert_called_once_with(linux, True, boot_mib=4)
            for extra in (fault, b"ROOM Read page=3 ", b"JOURNAL durable book=1 generation=4\n",
                          b"RETURN confirmed\n"):
                broken = before[:-len(fault)] + extra + fault
                with self.assertRaises(RuntimeError):
                    trial._split(broken, broken + linux, True)

    def test_corrupt_results(self):
        docs = Path(__file__).resolve().parents[1] / "docs"
        ref = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        report = json.loads((docs / "panel-journal.json").read_bytes())
        trial.check_result(report, ref)
        for key, value in (("fault.after_sha256", "1"*64), ("reopen.after_sha256", "0"*64),
                           ("fault.marked_frame", "a"*64), ("fault.watchdog_events", 0),
                           ("fault.armed_after_reset", True), ("fault.journal.writes", 4),
                           ("fault.io.journal_write_bytes", 1024), ("fault.fault_ns", 0),
                           ("reopen.io.journal_writes", 1), ("reopen.stock.base_unchanged", False),
                           ("fault.linux_boot_areas", [8 << 20] * 2), ("hardware_ready", True)):
            changed = copy.deepcopy(report)
            location = changed
            *path, last = key.split(".")
            for part in path:
                location = location[part]
            location[last] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                trial.check_result(changed, ref)


if __name__ == "__main__":
    unittest.main()

