"""Check timer and copy observations without a physical device or archived firmware."""
import copy
import json
import os
from pathlib import Path
import unittest

from . import flight_return as flight, stock_geometry as stock


class Interruptions(unittest.TestCase):
    def test_clock_is_explicit(self):
        base = ["qemu", "-accel", "tcg,thread=multi"]
        for shift in (0, 4):
            self.assertEqual(stock._counted(base, shift),
                             ["qemu", "-accel", "tcg,thread=single", "-icount", f"shift={shift},sleep=off"])
        self.assertEqual(base[-1], "tcg,thread=multi")
        for args, shift in ((base, 1), (base, False), (base, None), (base + ["-icount"], 0),
                            (base[:2], 0), (base * 2, 4)):
            with self.assertRaises(ValueError):
                stock._counted(args, shift)

    def test_no_rearm_or_early_reset(self):
        initial = dict(pending=True, resets=1, arms=1, acks=0, expirations=0,
                       **{"start-ns": 10, "now-ns": 10, "decision-ns": 0, "reset-ns": 10})
        reset = dict(initial, pending=False, resets=2, expirations=1,
                     **{"decision-ns": 100, "reset-ns": 102, "now-ns": 108})
        mounted = dict(reset, **{"now-ns": 340})
        args = [initial, reset, mounted]
        out = flight._timing(*args, 90)
        self.assertEqual((out["decision_ns"], out["reset_ns"], out["stock_ns"]), (90, 92, 238))
        for index, field, wrong in ((0, "pending", False), (0, "acks", 1), (1, "pending", True),
                                    (1, "resets", 1), (2, "expirations", 2), (2, "now-ns", 108),
                                    (1, "now-ns", 101), (2, "pending", True), (2, "arms", 2)):
            bad = copy.deepcopy(args)
            bad[index][field] = wrong
            with self.subTest(index=index, field=field), self.assertRaises(RuntimeError):
                flight._timing(*bad, 90)
        with self.assertRaises(RuntimeError):
            flight._timing(*args, 91)

    def test_no_credit_for_a_boundary_or_uncertain_phase(self):
        progress = dict(phase="tree", kernel=[80, 80], tree=[8, 12], shelf=[0, 0])
        lengths = (80, 40, 64)
        flight._progress(progress, "tree", lengths)
        for changes in (dict(kernel=[76, 80]), dict(tree=[0, 12]), dict(tree=[12, 8]),
                        dict(tree=[1, 12]), dict(tree=[8, 40]), dict(tree=[4, True]),
                        dict(shelf=[0, 4]), dict(phase="before"), dict(extra=[0, 0])):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                flight._progress(progress | changes, "tree", lengths)

    def test_milestones_never_return_serial_contents(self):
        data = b"U-Boot 2019.04-test\nPrivate information\nStarting kernel ...\n"
        self.assertEqual(flight.milestones(data), ["uboot", "announcement"])

    def test_evidence(self):
        docs = Path(__file__).resolve().parents[1] / "docs"
        report = json.loads((docs / "flight-return.json").read_bytes())
        reference = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        previous = json.loads((docs / "dispatch-return.json").read_bytes())
        flight.check_result(report, reference, previous)
        for path, value in (("hardware_ready", True), ("host_selected", False),
                            ("physical_watchdog_verified", True), ("physical_power_loss_verified", True),
                            ("control.mmc_before_init", 5), ("cases.before.mmc_before_init", False),
                            ("control.clock_shift", 4), ("control.host_wait_ms", 0),
                            ("control.stock.base_unchanged", False), ("cases.slow.clock_shift", 4),
                            ("cases.before.copied.kernel", [4, 4]), ("cases.tree.copied.tree", [0, 0]),
                            ("cases.kernel.copied.shelf", [4, 4]), ("cases.complete.copied.phase", "before"),
                            ("cases.slow.timer.decision_ns", 1), ("cases.before.timer.accepted", 1),
                            ("cases.kernel.loader_sha256", previous["cases"]["cut_copy"]["loader_sha256"]),
                            ("cases.tree.watchdog_events", 0), ("cases.shelf.guest_resets", 2),
                            ("cases.complete.timer.armed_after_reset", True),
                            ("cases.kernel.completion_record_empty", False),
                            ("cases.kernel.request_unanswered", False), ("cases.tree.input_unchanged", False),
                            ("cases.tree.io.msdc_mmio", 1), ("cases.shelf.io.guest_block_writes", 1),
                            ("cases.complete.stock.dm0_mounted", False)):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                changed = copy.deepcopy(report)
                obj = changed
                *keys, field = path.split(".")
                for key in keys:
                    obj = obj[key]
                obj[field] = value
                flight.check_result(changed, reference, previous)

    @unittest.skipUnless(os.environ.get("ZERO_TEST_FLIGHT") == "1" and os.environ.get("ZERO_WATCH_QEMU"),
                         "needs the private simulator and saved inputs")
    def test_replay(self):
        report = flight.run(os.environ["ZERO_WATCH_QEMU"])
        self.assertEqual(len(report["cases"]), 6)


if __name__ == "__main__":
    unittest.main()
