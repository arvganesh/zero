"""Check watchdog routes, timing and redaction with synthetic saved inputs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import watchdog_map as wd
from qemu.test_native_faults import DTS


EXTRA = """
    toprgu@10007000 {
        compatible = "mediatek,mt8512-wdt", "mediatek,mt6589-wdt", "syscon", "simple-mfd";
        reg = <0 0x10007000 0 0x1000>; interrupts = <0 57 2>; phandle = <0x71>;
        registered-in-atf = <1>; #reset-cells = <1>;
    };
    consys@18002000 {
        compatible = "mediatek,mt8512-consys";
        reg = <0 0x18002000 0 0x1000 0 0x10007000 0 0x100>;
    };
"""
LOG = """[    0.100000] other private-fixture-value
[    0.200000] [wdtk] kick watchdog
[    0.200050] watchdog0, mtk wdt start, wdd->status=8
[    0.200100] [wdtk] kick watchdog
[    0.200100] mtk-wdt 10007000.toprgu: Watchdog enabled (timeout=31 sec, nowayout=0)
[    0.900000] bd71828_set_wdt_fst: set CHG_WDT_FST
[   15.700099] [wdtk] kick watchdog
[   31.200101] [wdtk] kick watchdog
[   46.700101] [wdtk] kick watchdog
"""


def tree(extra=EXTRA):
    source = DTS.replace("psci {", extra + "psci {", 1)
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=source.encode(), stderr=subprocess.PIPE, timeout=5)


class Watchdog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = tree()

    def test_evidence_keeps_ownership_unknown(self):
        info = wd.validate(self.tree)
        self.assertIsNone(info["stock_linux"])
        self.assertFalse(info["hardware_ready"])
        self.assertTrue(info["registered_in_atf"])
        self.assertFalse(info["handoff_owner_verified"])
        self.assertIsNone(info["handoff_remaining_us"])
        self.assertFalse(info["expiry_sequence_verified"])
        self.assertEqual(info["interrupt"], dict(spi=57, flags=2, intid=89))
        self.assertEqual(info["mmio"], dict(base=0x10007000, size=4096, connectivity_alias_size=256))
        full = wd.validate(self.tree, LOG.replace("\n", "\r\n"))
        self.assertEqual(full["stock_linux"], dict(
            timeout_seconds=31, nowayout=False, start_status=8, kick_count=5, startup_kicks=2,
            intervals=3, interval_min_us=15499999, interval_median_us=15500000,
            interval_max_us=15500002, gaps_at_least_timeout=0))
        self.assertNotRegex(json.dumps(full), r"private|wdtk|toprgu|watchdog0|phandle|/")
        late = wd.validate(self.tree, LOG.replace("46.700101", "62.200101"))
        self.assertEqual(late["stock_linux"]["gaps_at_least_timeout"], 1)
        self.assertFalse(late["expiry_sequence_verified"])

    def test_malformed_trees_and_overrides(self):
        for raw in (None, b"", self.tree[:-1], bytes(wd.MAX_TREE + 1), tree("")):
            with self.assertRaises(ValueError):
                wd.validate(raw)
        for old, new in (
                ("mt8512-wdt", "mt8513-wdt"), ("0 57 2", "0 190 2"), ("0 57 2", "0 57 4"),
                ("registered-in-atf = <1>;", ""), ("registered-in-atf = <1>", "registered-in-atf"),
                ("registered-in-atf = <1>", "registered-in-atf = <0>"),
                ("#reset-cells = <1>", "#reset-cells = <2>"),
                ("0x10007000 0 0x1000", "0x10007000 0 0x2000"),
                ("0x10007000 0 0x100>", "0x10007000 0 0x101>"),
                ("0 0x10007000 0 0x100>", ">"), ("mt8512-consys", "other-consys")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                wd.validate(tree(EXTRA.replace(old, new, 1)))
        for prop in ('status = "disabled"', "interrupt-parent = <4>", "interrupts-extended = <1 0 57 2>",
                     "timeout-sec = <12>", "linux,phandle = <0x71>"):
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                wd.validate(tree(EXTRA.replace("toprgu@10007000 {", "toprgu@10007000 { " + prop + ";")))

    def test_conflicting_resources(self):
        for prop in ('compatible = "other", "mediatek,mt6589-wdt"', "interrupts = <0 57 8>",
                     "interrupt-parent = <4>; interrupts = <0 57 2>",
                     "reg = <0 0x10006fff 0 2>", "reg = <0 0x10007fff 0 1>",
                     "reg = <0 0x10007000 0 0x100>", "reg = <0 0x10007000 0>",
                     "reg = <0xffffffff 0xffffffff 0 1>"):
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                wd.validate(tree(EXTRA + "other { " + prop + "; };"))
        wd.validate(tree(EXTRA + "other { reg = <0 0x10008000 0 1>; };"))

    def test_incomplete_mixed_or_disordered_logs(self):
        for log in ("", b"text", LOG[:300], LOG + LOG, LOG + "\0", LOG + "[WDK] changed",
                    LOG.replace("31 sec", "30 sec"), LOG.replace("nowayout=0", "nowayout=1"),
                    LOG.replace("status=8", "status=1"), LOG.replace("10007000", "10008000"),
                    LOG.replace("46.700101", "31.200101"), LOG.replace("15.700099", "0.100001"),
                    LOG.replace("31.200101", "31.20abc1"), LOG.replace("wdtk", "other"),
                    LOG + "[   48.000000] watchdog0, mtk wdt stop", "x" * (wd.MAX_LOG + 1)):
            with self.assertRaises(ValueError) as error:
                wd.validate(self.tree, log)
            self.assertNotIn("private-fixture-value", str(error.exception))

    def test_bounded_regular_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dtb, log = root / "tree", root / "private-log"
            dtb.write_bytes(self.tree)
            log.write_text(LOG)
            self.assertEqual(wd.saved(dtb, log), wd.validate(self.tree, LOG))
            link, fifo = root / "private-link", root / "private-fifo"
            link.symlink_to(log)
            os.mkfifo(fifo)
            for path in (link, fifo, root, root / "missing"):
                with self.assertRaises(ValueError) as error:
                    wd.saved(dtb, path)
                self.assertNotIn(str(root), str(error.exception))
            for data in (b"", b"\xff", bytes(wd.MAX_LOG + 1)):
                log.write_bytes(data)
                with self.assertRaises(ValueError):
                    wd.saved(dtb, log)

    def test_local_pair_if_available(self):
        dtb = amaro.LIVE_DTB
        log = dtb.parent.parent / "dmesg.txt"
        if not dtb.is_file() or not log.is_file():
            self.skipTest("Saved evidence unavailable")
        report = wd.saved(dtb, log)
        timing = report["stock_linux"]
        self.assertEqual((timing["kick_count"], timing["intervals"]), (230, 228))
        self.assertEqual((timing["interval_min_us"], timing["interval_median_us"],
                          timing["interval_max_us"]), (15499838, 15500342, 15501601))
        self.assertFalse(report["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
