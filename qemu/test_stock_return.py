"""Negative and optional full tests of the paired Bellatrix4 cold boots."""
import hashlib
import json
import mmap
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from qemu import stock_return as trial
from qemu.test_idle_card import access


class Evidence(unittest.TestCase):
    def test_loader_may_only_touch_two_low_regions_before_launch(self):
        with mmap.mmap(-1, trial.LOW_SIZE) as memory:
            seed = trial.high._seed(memory)
            with self.assertRaises(RuntimeError):
                trial._preload(memory, seed)
            struct.pack_into("<II", memory, 0x100, 0x504c504c, 1 << 30)
            struct.pack_into("<QQ", memory, 0x1030, 0x40000100, 0x44e00000)
            self.assertEqual(trial._preload(memory, seed), hashlib.sha256(memory).digest())
            for offset in (0, 0xff, 0x3dc, 0xfff, 0x1040, trial.LOW_SIZE - 1):
                with self.subTest(offset=offset), self.assertRaises(RuntimeError):
                    memory[offset] ^= 1
                    trial._preload(memory, seed)
                memory[offset] ^= 1

    def test_stall_changes_only_first_arm_instruction(self):
        data = b"prefix" + b"code" + b"suffix"
        entry = dict(offset=6, file_size=4, start=trial.high.ENTRY)
        layout = dict(segments=[entry])
        altered, tree = trial._variant("stalled", layout, data, b"tree", None, 0)
        self.assertEqual(altered, b"prefix\xfe\xff\xff\xeasuffix")
        self.assertEqual(tree, b"tree")
        for invalid in (dict(offset=-1), dict(offset=len(data) - 3), dict(file_size=3),
                        dict(start=0x40008000)):
            with self.assertRaises(ValueError):
                trial._variant("stalled", dict(segments=[entry | invalid]), data, b"", None, 0)
        with self.assertRaises(ValueError):
            trial._variant("stalled", layout, altered, b"", None, 0)
        with self.assertRaises(ValueError):
            trial._variant("unknown", layout, data, b"", None, 0)

    def test_stall_needs_running_cpu_and_stable_pc(self):
        mon = Mock()
        mon.regs.return_value = "R15=46008000"
        mon.command.return_value = dict(running=True)
        with patch.object(trial.time, "sleep"):
            self.assertEqual(trial._stopped(mon, "stalled")["running_samples"], 3)
            mon.command.return_value = dict(running=False)
            with self.assertRaises(RuntimeError):
                trial._stopped(mon, "stalled")
            mon.command.return_value = dict(running=True)
            for i in (1, 3, 4):
                mon.regs.side_effect = ["R15=46008000"] * i + ["R15=46008004"]
                with self.assertRaises(RuntimeError):
                    trial._stopped(mon, "stalled")

    def test_dma_sequence_and_touch_pairs_must_be_relocated(self):
        def write(address, value):
            return access(address, op="write").replace(b"value 0x0", f"value {value:#x}".encode())
        frame = (write(0x1400df08, 0x47400000) + write(0x15007f00, 0x47000000)
                 + write(0x1500af00, 0x47400000))
        pair = write(0x1100019c, 0x47a01000) + write(0x110001a0, 0x47a01040)
        good = pair * 3 + frame * 7
        self.assertEqual(trial._check_dma(good, 7), 3)
        for invalid in (good + frame, good[len(pair):], good.replace(b"47400000", b"41400000", 1),
                        good.replace(b"47000000", b"41000000"), good.replace(b"47a01040", b"41a01040"),
                        good + write(0x1100019c, 0x47a01000)):
            with self.assertRaises(RuntimeError):
                trial._check_dma(invalid, 7)

    def test_replacement_or_changed_disk_prevents_stock_boot(self):
        def create(root, formatted):
            self.assertTrue(formatted)
            disk = root / "synthetic.raw"
            disk.write_bytes(b"example")
            disk.chmod(0o400)
            return disk

        def replace(qemu, root, disk, *unused):
            disk.rename(root / "original")
            create(root, True)

        with patch.object(trial.stock, "SIZE", 7), patch.object(trial.stock, "_base", create), \
                patch.object(trial.stock, "_start_stock") as boot:
            with patch.object(trial, "_try_reader", side_effect=replace), self.assertRaises(RuntimeError):
                trial._pair(None, "reading", {}, b"", b"", b"")
            with patch.object(trial, "_try_reader"), \
                    patch.object(trial.stock, "_digest", side_effect=[b"before", b"after"]), \
                    self.assertRaises(RuntimeError):
                trial._pair(None, "reading", {}, b"", b"", b"")
            boot.assert_not_called()

    def test_symlinks_and_stale_evidence_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = root / "synthetic.raw"
            disk.symlink_to(root / "missing")
            with self.assertRaises(ValueError):
                trial._identity(disk)
            for name in ("uart", "trace"):
                evidence = root / name
                evidence.symlink_to(root / "missing")
                with self.assertRaisesRegex(RuntimeError, "Stale"):
                    trial.stock._start_stock(None, root, disk, True, b"")
                evidence.unlink()


@unittest.skipUnless(os.getenv("ZERO_TEST_STOCK_RETURN") == "1" and os.getenv("ZERO_BELLATRIX_QEMU"),
                     "requires the local archived release, AO5 metadata and Bellatrix4")
class FullTrial(unittest.TestCase):
    def test_cold_start_after_each_trial(self):
        result = trial.run(os.environ["ZERO_BELLATRIX_QEMU"])
        self.assertNotIn(str(Path.home()), json.dumps(result))
        self.assertEqual(result["protected_bank_bytes"], 48 << 20)
        self.assertEqual(result["entry"], 0x46008000)
        self.assertEqual(result["controls"]["reads"], 2)
        self.assertEqual(result["controls"]["writes"], 1)
        self.assertEqual(set(result["cases"]), {"reading", "refused", "stalled"})
        self.assertFalse(result["hardware_ready"])
        for pair in result["cases"].values():
            self.assertTrue(pair["same_base"] and pair["checked_before_stock"])
            self.assertEqual(pair["stock"]["user_store"], "mounted")
            self.assertTrue(pair["stock"]["dm0_mounted"])
            self.assertTrue(pair["stock"]["stock_arm32_entry"])
            self.assertEqual(pair["stock"]["overlay_write_partitions"], [10])


if __name__ == "__main__":
    unittest.main()
