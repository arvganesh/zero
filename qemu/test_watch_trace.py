"""Offline watchdog evidence tests with synthetic event streams only."""
import unittest
from unittest.mock import patch

from . import watch_trace as trial
from .test_guest_trace import CARD, RESET as PSCI, SMC
from .test_idle_card import access
from .test_stock_geometry import SETUP, BOOT, ENTRY, SYSTEM, HEADER, UPDATE
from .test_warm_trace import START, STOP, READY, RESET as HOST_RESET, FRAME, TOUCH


EXPIRED = b"watchdog_perform_action action=0\n"
STOCK = BOOT + ENTRY + SYSTEM + HEADER + UPDATE
ACTIVE = TOUCH * 4 + FRAME * 7


def trace(zero=b"", expiry=EXPIRED, stock=STOCK):
    return SETUP + START + zero + expiry + stock + STOP


class WatchTrace(unittest.TestCase):
    def test_pre_mmio_and_active_trials(self):
        for frames in (0, 1, 7):
            zero = TOUCH * 4 + FRAME * frames if frames else b""
            idle, stock = trial.validate(trace(zero, stock=CARD + SMC + STOCK), frames)
            self.assertEqual(idle["snapshot_setup_writes"], 2)
            self.assertEqual(idle["guest_block_reads"], 0)
            self.assertEqual(idle["guest_block_writes"], 0)
            self.assertEqual(idle["msdc_mmio"], 0)
            self.assertEqual(idle.get("touch_transfers", 0), 4 if frames else 0)
            self.assertIs(idle["hardware_ready"], False)
            self.assertEqual(stock["kernel_read_bytes"], 10_658_807)
            self.assertTrue(stock["stock_arm32_entry"])
            self.assertTrue(stock["p8_read_after_entry"])
            self.assertTrue(stock["p10_header_read"])
            self.assertEqual(stock["overlay_write_partitions"], [10])

    def test_no_peripheral_use_before_early_timeout(self):
        for row in (CARD, access(0x11002014), FRAME, TOUCH, SMC, ENTRY, BOOT, UPDATE, ACTIVE):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(row), 0)

    def test_only_an_uninterrupted_watchdog_reset(self):
        for bad in (b"", EXPIRED[:-1], b"x" + EXPIRED, EXPIRED * 2, PSCI,
                    EXPIRED.replace(b"=0", b"=00"), EXPIRED.replace(b"=0", b"=1"),
                    EXPIRED.replace(b"=0", b"=3"), EXPIRED.replace(b"perform", b"set"),
                    STOP + HOST_RESET + READY + START, STOP + EXPIRED + START):
            with self.subTest(bad=bad[:45]), self.assertRaises(RuntimeError):
                trial.validate(trace(expiry=bad), 0)
        for bad in (HOST_RESET, EXPIRED, START, STOP, READY, SETUP, b"unknown\n", PSCI,
                    PSCI.replace(b"84000009", b"84000008"), PSCI.replace(b"84000009", b"84000012"),
                    PSCI.replace(b"84000009", b"c4000012"), b"watchdog_perform_action action=2\n"):
            for data in (bad + trace(), trace(ACTIVE + bad), trace(stock=bad + STOCK),
                         trace(stock=STOCK + bad), trace() + bad):
                with self.assertRaises(RuntimeError):
                    trial.validate(data, 7 if ACTIVE in data else 0)

    def test_active_trial_needs_touch_dma_and_no_storage(self):
        for bad in (CARD, access(0x11cd0000), BOOT, UPDATE, ENTRY, FRAME, TOUCH[:-1]):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(ACTIVE + bad), 7)
        for bad in (FRAME * 7, TOUCH * 2 + FRAME * 7, ACTIVE.replace(b"0x47400000", b"0x47400004", 1)):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(bad), 7)
        for frames in (False, True, None, -1, 7.0):
            with self.assertRaises(ValueError):
                trial.validate(trace(ACTIVE), frames)
        for frames in (0, 6, 8, 1 << 60):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(ACTIVE), frames)

    def test_complete_unambiguous_stock_phase(self):
        for part in (SETUP, START, BOOT, ENTRY, SYSTEM, HEADER, UPDATE):
            with self.assertRaises(RuntimeError):
                trial.validate(trace().replace(part, b""), 0)
        for bad in (CARD[:-1], SMC[:-1], access(0, cpu=7), ENTRY, b"x" * 513 + b"\n"):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(stock=STOCK + bad), 0)
        for bad in (ENTRY + SMC + ENTRY, ENTRY.replace(b"R04=", CARD + b"R04=")):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(stock=STOCK.replace(ENTRY, bad)), 0)

    def test_length_and_truncation(self):
        full = trace(ACTIVE)
        with patch.object(trial.warm_trace, "TRACE_LIMIT", len(full) - 1):
            with self.assertRaises(RuntimeError):
                trial.validate(full, 7)
        for end in range(len(full)):
            with self.assertRaises(RuntimeError):
                trial.validate(full[:end], 7)


if __name__ == "__main__":
    unittest.main()
