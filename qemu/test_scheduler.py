"""Exercise actual USR faults, preemption and drivers in the AO5 emulator."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu.test_native_faults import reader_dtb
from qemu import book_image


class SchedulerBoot(unittest.TestCase):
    def test_recovery(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            args = amaro.build(True, dtb=reader_dtb(tmp), book=True, kernel_check=True)
            card = Path(tmp) / "test.raw"
            book_image.create(card)
            proc = subprocess.run(args + book_image.drive(card) +
                                  ["-display", "none", "-serial", "stdio"],
                                  input=b"nq", capture_output=True, timeout=30, check=True)
        log = proc.stdout.decode()
        self.assertEqual([line for line in log.splitlines() if "!" in line],
                         [f"!S{i}/4" for i in (1, 2, 3, 4, 2, 3, 4)] + ["!S2/6", "!S3/6"], log)
        for marker in ["PASS timer preemption and hash retry", "PASS async FIFO and backpressure",
                       "PASS live service restart and watchdog", "PASS sleeping task", "PASS driver fault containment",
                       "PASS watchdog across service yields", "PASS sleeping service keeps its budget",
                       "PASS FocalTech 5452", "PASS eMMC FAT32", "PAGE 1 bpp=8",
                       "PAGE 2 bpp=8", "DONE micro"]:
            self.assertIn(marker, log)
        self.assertEqual(log.count("PASS EL0 translation"), 1)


if __name__ == "__main__":
    unittest.main()
