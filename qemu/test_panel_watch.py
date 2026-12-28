"""Generated traces for an automatic return following a failed startup or wake scan."""
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from . import panel_watch as trial
from .test_warm_trace import START
from .test_watch_trace import EXPIRED, PSCI, HOST_RESET, TOUCH, CARD, trace
from .test_wrot_trial import REPLAY, frame, event


class PanelWatch(unittest.TestCase):
    def test_startup_trace(self):
        setup = event(0x14004d08, 1, peer=True) + event(0x14004d08, 1, peer=True, read=True)
        reads = [event(addr, value, read=True) for addr, value in
                 [(0x1400a004, 0), (0x14004008, 2), (0x14004d58, 0),
                  (0x14004d5c, 1), (0x14004d04, 0), (0x14004d08, 0)]]
        data = trace(b"".join(reads)).replace(START, setup + START, 1)
        io, stock = trial._trace(data, startup=True)
        self.assertEqual(io["guest_block_writes"], 0)
        self.assertTrue(stock["stock_arm32_entry"])
        for change in (setup, *reads, START, EXPIRED):
            with self.assertRaises((ValueError, RuntimeError)):
                trial._trace(data.replace(change, b""), startup=True)
        for inserted in (PSCI, HOST_RESET, EXPIRED, CARD, event(0x14006000, 7),
                         event(0x15001020, 1), event(0x14004d08, 0, read=True, peer=True)):
            with self.assertRaises((ValueError, RuntimeError)):
                trial._trace(data.replace(EXPIRED, inserted + EXPIRED), startup=True)
        with self.assertRaises(RuntimeError):
            trial._trace(data.replace(reads[3], event(0x14004d5c, 0, read=True)), startup=True)

    def test_startup_console(self):
        before = b"PASS EL0 translation\nPASS ARM32 SVC\nPASS AO5 timer=13000000\nPASS RAM shelf records=3\n"
        after = b"U-Boot\n"
        with patch.object(trial.stock, "_serial", return_value=True) as parse:
            self.assertTrue(trial._serial(before, before + trial.FAULT + after, startup=True))
            parse.assert_called_once_with(after, True, boot_mib=4)
            for extra in (trial.FAULT, b"ROOM Home", b"RETURN confirm", b"INKSAVE1 ", b"POWER resumed",
                          b"PASS ARM32 SVC", b"PASS EL0 translation"):
                with self.assertRaises(RuntimeError):
                    trial._serial(before, before + trial.FAULT + extra + after, startup=True)

    def test_continuous_trace(self):
        scans = b"".join(frame() * 7)
        active = TOUCH * 4 + scans + b"".join(REPLAY)
        io, stock = trial._trace(trace(active))
        self.assertEqual(io["msdc_mmio"], 0)
        self.assertEqual(stock["overlay_write_partitions"], [10])
        for broken in (active + CARD, active + PSCI, active + HOST_RESET,
                       active + event(0x1400df08, 1), TOUCH * 4 + scans,
                       active + b"".join(frame()), active.replace(REPLAY[0], b""),
                       active.replace(REPLAY[-1], b""), active.replace(scans, b"".join(frame() * 6))):
            with self.assertRaises((ValueError, RuntimeError)):
                trial._trace(trace(broken))
        for change in (b"", PSCI, HOST_RESET, EXPIRED * 2):
            with self.assertRaises(RuntimeError):
                trial._trace(trace(active, expiry=change))

    def test_no_false_wake_or_checkpoint(self):
        before = (b"PASS ARM32 SVC\nRETURN confirm\nRETURN cancelled\n"
                  b"ROOM Read page=2 size=1 dark=false marks=1 x\nPOWER standby cover\n")
        after = b"U-Boot\n" + trial.stock.LOOP + b"\n" + trial.stock.MOUNT
        with patch.object(trial.stock, "_serial", return_value=True) as parse:
            self.assertTrue(trial._serial(before, before + trial.FAULT + after))
            parse.assert_called_once_with(after, True, boot_mib=4)
            for damaged in (b"", trial.FAULT * 2, trial.FAULT + b"POWER resumed\n",
                            trial.FAULT + b"INKSAVE1 0 2 ", trial.FAULT + b"DONE micro\n",
                            trial.FAULT + b"RETURN confirmed\n", b"ERROR\n"):
                with self.assertRaises(RuntimeError):
                    trial._serial(before, before + damaged + after)

    def test_result_rejects_wrong_source_and_timing(self):
        docs = Path(__file__).resolve().parents[1] / "docs"
        reference = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        reports = json.loads((docs / "panel-watch.json").read_bytes())
        for name, item in reports.items():
            self.assertEqual(item["phase"], name)
            trial.check_result(item, reference)
        for case, key, value in (("startup", "acknowledgments", 1), ("startup", "pulses", 1),
                                 ("healthy", "expirations", 1), ("healthy", "pulses", 1)):
            changed = copy.deepcopy(reports[case])
            changed["timer"][key] = value
            with self.assertRaises(RuntimeError):
                trial.check_result(changed, reference)
        report = reports["wake"]
        for key, value in (("host_resets", 1), ("watchdog_events", 0), ("guest_resets", 2),
                           ("boot_model.boot_area_bytes", 8 << 20), ("linux_boot_areas", [4 << 20, 8 << 20]),
                           ("reader_sha256", "xyz"), ("confirmed_frames", 8), ("buffers_unchanged", False), ("wake_confirmed", True),
                           ("timer.pending_after_reset", True), ("timer.fault_ns", 0),
                           ("timer.expirations", 0), ("timer.pulses_before_fault", 0),
                           ("timer.last_check_ns", report["timer"]["fault_ns"]),
                           ("stock.base_unchanged", False), ("io.guest_block_writes", 1),
                           ("physical_fallback_verified", True), ("hardware_ready", True)):
            broken = copy.deepcopy(report)
            section, _, name = key.rpartition(".")
            (broken[section] if section else broken)[name] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                trial.check_result(broken, reference)


@unittest.skipUnless(os.getenv("ZERO_TEST_PANEL_WATCH") == "1" and os.getenv("ZERO_CAPACITY_QEMU"),
                     "requires Bellatrix4 with the runtime timer and local archived control")
class Emulator(unittest.TestCase):
    def test_one_attempt(self):
        hashes = set()
        for phase in ("startup", "wake", "healthy"):
            with self.subTest(phase=phase):
                result = trial.run(os.environ["ZERO_CAPACITY_QEMU"], startup=phase == "startup",
                                   healthy=phase == "healthy")
                self.assertEqual(result["watchdog_events"], int(phase != "healthy"))
                self.assertTrue(result["stock"]["dm0_mounted"])
                self.assertFalse(result["hardware_ready"])
                hashes.add(result["reader_sha256"])
        self.assertEqual(len(hashes), 1)


if __name__ == "__main__":
    unittest.main()
