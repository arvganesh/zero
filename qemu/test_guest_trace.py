"""Generated guest PSCI traces. No emulator, vendor input or captured data."""
import unittest

from . import guest_trace as trial
from .test_idle_card import access
from .test_stock_geometry import SETUP, BOOT, ENTRY, SYSTEM, HEADER, UPDATE
from .test_warm_trace import START, STOP, READY, RESET as HOST_RESET, FRAME, TOUCH


RESET = (b"arm_psci_call PSCI Call x0=0x0000000084000009 x1=0x0000000000000000 "
         b"x2=0x0000000000000000 x3=0x0000000000000000 cpuid=0x0\n")
SMC = RESET.replace(b"84000009", b"84000003").replace(b"x1=0x0000000000000000", b"x1=0x0000000000000001")
READER = TOUCH * 4 + FRAME * 8
CARD = access(0x11230000, name="mtk-msdc")
LINUX = BOOT + ENTRY + SYSTEM + HEADER + UPDATE


def trace(reader=READER, reset=RESET, stock=LINUX):
    return SETUP + START + reader + reset + stock + STOP


class GuestTrace(unittest.TestCase):
    def test_reader_then_stock_in_one_run(self):
        for frames in (7, 8, 10):
            stock = (CARD + SMC + BOOT + access(0x11cd0000, cpu=-1) + ENTRY + SMC + SYSTEM
                     + SMC.replace(b"cpuid=0x0", b"cpuid=0x1") + HEADER + UPDATE)
            idle, boot = trial.validate(trace(TOUCH * 4 + FRAME * frames, stock=stock), frames)
            self.assertEqual(idle["touch_transfers"], 4)
            self.assertEqual(idle["snapshot_setup_writes"], 2)
            self.assertEqual(idle["guest_block_reads"], 0)
            self.assertEqual(idle["guest_block_writes"], 0)
            self.assertEqual(idle["msdc_mmio"], 0)
            self.assertEqual(boot["overlay_write_partitions"], [10])
            self.assertEqual(boot["kernel_read_bytes"], 10658807)
            self.assertTrue(boot["stock_arm32_entry"])

    def test_exact_guest_cpu_call_once(self):
        for bad in (b"", RESET[:-1], RESET + RESET, SMC, SMC + RESET, HOST_RESET,
                    RESET.replace(b"cpuid=0x0", b"cpuid=0x1"),
                    RESET.replace(b"84000009", b"84000008"),
                    RESET.replace(b"84000009", b"84000012"),
                    STOP + HOST_RESET + READY + START, STOP + RESET + START):
            with self.subTest(bad=bad[:50]), self.assertRaises(RuntimeError):
                trial.validate(trace(reset=bad), 8)
        for reg in (1, 2, 3):
            extra = RESET.replace(f"x{reg}=0x0".encode(), f"x{reg}=0x1".encode())
            with self.assertRaises(RuntimeError):
                trial.validate(trace(reset=extra), 8)

    def test_reject_host_and_duplicate_boundaries(self):
        for bad in (SETUP, HOST_RESET, START, STOP, RESET, READY, b"\n", b"\0\n"):
            for raw in (bad + trace(), trace(READER + bad), trace(stock=bad + LINUX),
                        trace(stock=LINUX + bad), trace() + bad):
                with self.assertRaises(RuntimeError):
                    trial.validate(raw, 8)

    def test_zero_rejects_storage_and_incomplete_display(self):
        for bad in (CARD, access(0x11cd0000), BOOT, UPDATE, ENTRY, TOUCH[:-1], FRAME, FRAME[:-1]):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(READER + bad), 8)
        for bad in (TOUCH * 2 + FRAME * 8, FRAME * 8, TOUCH * 4 + FRAME * 7,
                    READER.replace(b"0x47400000", b"0x47400004", 1)):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(reader=bad), 8)
        for n in (0, -1, 1.0, True):
            with self.assertRaises(ValueError):
                trial.validate(trace(), n)
        for n in (7, 9, 1 << 50):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(), n)

    def test_stock_rejects_other_resets_and_torn_records(self):
        for bad in (SMC[:-1], SMC.replace(b"cpuid=0x0", b"cpuid=0x2"),
                    RESET.replace(b"cpuid=0x0", b"cpuid=0x1"),
                    RESET.replace(b"84000009", b"84000008"),
                    RESET.replace(b"84000009", b"84000012"),
                    RESET.replace(b"84000009", b"c4000012"),
                    CARD[:-1], CARD.replace(b"size 4", b"size 3"), access(0, cpu=7)):
            with self.assertRaises(RuntimeError):
                trial.validate(trace(stock=LINUX + bad), 8)
        for event in (SMC, CARD):
            for bad in (ENTRY + event + ENTRY, ENTRY.replace(b"R04=", event + b"R04=")):
                with self.assertRaises(RuntimeError):
                    trial.validate(trace(stock=LINUX.replace(ENTRY, bad)), 8)
        for missing in (SETUP, START, BOOT, ENTRY, SYSTEM, HEADER, UPDATE):
            with self.assertRaises(RuntimeError):
                trial.validate(trace().replace(missing, b""), 8)

    def test_truncated_trace(self):
        complete = trace()
        for end in range(len(complete)):
            with self.assertRaises(RuntimeError):
                trial.validate(complete[:end], 8)


if __name__ == "__main__":
    unittest.main()
