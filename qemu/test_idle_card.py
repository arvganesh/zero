"""Trace and overlay checks using generated inputs only."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from qemu import idle_card as trial


def block(op, offset, size):
    return f"blk_co_{op} blk 0x1 bs 0x2 offset {offset} bytes {size} flags 0x0\n".encode()


def access(address, name="serial", cpu=0, op="read"):
    return (f"memory_region_ops_{op} cpu {cpu} mr 0xa addr {address:#x} value 0x0 "
            f"size 4 name '{name}'\n").encode()


HEAD = block("pwritev", 0, 65536)
TAIL = block("pwritev", 65536, 131072)
SETUP = HEAD + TAIL
UART = access(0x11002014)
LIVE = SETUP + UART


class Evidence(unittest.TestCase):
    def test_rejection_requires_silence_after_setup(self):
        report = trial.validate(SETUP, rejected=True)
        self.assertEqual(report, trial.validate(LIVE))
        self.assertFalse(report["hardware_ready"])
        self.assertEqual(report["snapshot_setup_writes"], 2)
        self.assertEqual(report["guest_block_reads"], 0)
        self.assertEqual(report["guest_block_writes"], 0)
        self.assertEqual(report["msdc_mmio"], 0)
        for trace in (SETUP, SETUP + access(0x11002014, cpu=-1)):
            with self.assertRaises(RuntimeError):
                trial.validate(trace)
        with self.assertRaises(RuntimeError):
            trial.validate(LIVE, rejected=True)

    def test_snapshot_exemption_has_precise_boundaries(self):
        for bad in (b"", HEAD, TAIL, TAIL + HEAD, SETUP * 2, UART + SETUP,
                    SETUP.replace(b"bs 0x2", b"bs 0x3", 1),
                    SETUP.replace(b"blk 0x1", b"blk 0x3", 1),
                    SETUP.replace(b"bytes 65536", b"bytes 512"),
                    SETUP.replace(b"pwritev", b"preadv"),
                    SETUP.replace(b"flags 0x0", b"flags 0x1")):
            with self.subTest(setup=bad), self.assertRaises(RuntimeError):
                trial.validate(bad + UART)

    def test_reads_or_writes_reject_even_on_same_handle(self):
        for extra in (HEAD, TAIL, block("pwritev", 1024, 512), block("preadv", 0, 512),
                      block("preadv", 0, 0), b"blk_co_future\n", b"invalid\n",
                      UART[:-1], b"\n", b"x" * 513 + b"\n"):
            with self.subTest(extra=extra), self.assertRaises(RuntimeError):
                trial.validate(LIVE + extra)

    def test_catches_mmio_by_name_or_address(self):
        for base in (0x11230000, 0x11cd0000):
            for address in (base - 2, base, base + 4092):
                for op in ("read", "write"):
                    with self.assertRaises(RuntimeError):
                        trial.validate(LIVE + access(address, op=op))
            trial.validate(LIVE + access(base - 4) + access(base + 4096))
        for name in ("mtk-msdc", "mtk-msdc.top"):
            with self.assertRaises(RuntimeError):
                trial.validate(LIVE + access(0x234, name, cpu=-1))

    def test_require_expected_snapshot_chain(self):
        base = {"filename": "synthetic.raw", "format": "raw", "virtual-size": trial.SIZE}
        overlay = {"active": True, "ro": False, "drv": "qcow2", "backing_file_depth": 1,
                   "backing_file": "synthetic.raw", "image": {
                       "backing-image": base, "format": "qcow2", "virtual-size": trial.SIZE}}
        drive = {"device": "sd0", "inserted": overlay}
        trial.check_drive([drive])
        for bad in ([], [drive, drive], [{}], [dict(drive, device="sd1")]):
            with self.assertRaises(RuntimeError):
                trial.check_drive(bad)
        for key, value in (("backing_file_depth", 2), ("backing_file", "other.raw"),
                           ("active", False), ("ro", True), ("drv", "raw")):
            with self.assertRaises(RuntimeError):
                trial.check_drive([dict(drive, inserted={**overlay, key: value})])
        for change in ({"virtual-size": trial.SIZE + 1}, {"filename": "other.raw"},
                       {"format": "qcow2"}, {"backing-image": base}):
            changed = deepcopy(drive)
            changed["inserted"]["image"]["backing-image"].update(change)
            with self.assertRaises(RuntimeError):
                trial.check_drive([changed])

    def test_positive_control_needs_both_windows_and_all_transfers(self):
        parts = [access(trial.TOP, "mtk-msdc.top", cpu=-1),
                 access(trial.BASE, "mtk-msdc", cpu=-1)]
        parts += [block(op, trial.LBA * 512, 512) for op in ("preadv", "pwritev", "preadv")]

        def check(rows):
            with patch.object(trial, "_control", side_effect=(SETUP, SETUP + b"".join(rows))):
                return trial.controls(Path(__file__))

        self.assertEqual(check(parts)["reads"], 2)
        for index in range(len(parts)):
            with self.assertRaises(RuntimeError):
                check(parts[:index] + parts[index + 1:])
        swapped = parts[:2] + [parts[3], parts[2], parts[4]]
        for bad in (swapped, parts + [UART], parts + parts):
            with self.assertRaises(RuntimeError):
                check(bad)


@unittest.skipUnless(os.environ.get("ZERO_BELLATRIX_QEMU"), "requires local Bellatrix4")
class VirtualDisk(unittest.TestCase):
    def test_qtest_overlay_controls(self):
        result = trial.controls(os.environ["ZERO_BELLATRIX_QEMU"])
        self.assertTrue(result["cpu_stopped"] and result["base_sector_unchanged"])
        self.assertTrue(result["readback_matched"])
        self.assertEqual((result["reads"], result["writes"]), (2, 1))
        self.assertNotIn("synthetic.raw", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
