"""Run a synthetic diskless AO5 caller without any private captures."""
import hashlib
import json
import mmap
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import return_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM

BASE = 0x45800000
IMAGE = dict(entry=BASE, stack_start=BASE+0x18000, stack_end=BASE+0x1C000,
             segments=[dict(end=BASE+4096, start=BASE, file_size=4, offset=0)])


class Evidence(unittest.TestCase):
    def test_unchanged_window_guard_and_stack(self):
        tree = b"tree"
        with mmap.mmap(-1, BASE+0x20000-trial.RAM) as memory:
            at = trial.DTB - trial.RAM
            memory[at:at+4] = tree
            with self.assertRaisesRegex(RuntimeError, "load"):
                trial._prepare(memory, IMAGE, b"code", tree)
            memory[BASE-trial.RAM:BASE-trial.RAM+4] = b"code"
            with self.assertRaisesRegex(RuntimeError, "tree"):
                trial._prepare(memory, IMAGE, b"code", b"oops")
            before = trial._prepare(memory, IMAGE, b"code", tree)
            with self.assertRaisesRegex(RuntimeError, "stack"):
                trial._finish(memory, IMAGE, before)
            memory[IMAGE["stack_end"]-trial.RAM-4] = 1
            trial._finish(memory, IMAGE, before)
            for point in (trial.LOW[0], trial.LOW[1]-1, trial.DTB, BASE,
                          IMAGE["stack_start"]-1, IMAGE["stack_start"], IMAGE["stack_end"],
                          BASE+0x1ffff):
                i = point - trial.RAM
                memory[i] ^= 1
                with self.subTest(address=point), self.assertRaises(RuntimeError):
                    trial._finish(memory, IMAGE, before)
                memory[i] ^= 1

    def test_registers_and_control_flow(self):
        regs = {0: 0, 4: 4, 5: 10, 6: 66, 7: 77, 8: 88, 9: 0x600001d3, 10: BASE+32,
                12: trial.RETURNED, 13: IMAGE["stack_end"], 14: BASE+12, 15: BASE+28}
        codes = [4, 10, 0]
        self.assertEqual(trial._verify(regs, IMAGE, codes), codes)
        for register in regs:
            for value in (None, trial.LOST):
                with self.subTest(reg=register, value=value), self.assertRaises(RuntimeError):
                    changed = dict(regs)
                    if value is None:
                        del changed[register]
                    else:
                        changed[register] = value
                    trial._verify(changed, IMAGE, codes)

    def test_missing_map_skips_and_conflict_stops_before_build(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(trial, "_build") as build:
            path = Path(tmp)
            dtb = path / "tree"
            self.assertEqual(trial.run("", dtb, path), "not run")
            dtb.write_bytes(compile_tree(DTS))
            (path / "iomem.txt").write_text(IOMEM.replace("5f400000-",
                "  47fe0000-47fe0000 : reserved\n5f400000-"))
            with self.assertRaisesRegex(ValueError, "overlaps"):
                trial.run("", dtb, path)
            build.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "macOS reader build required")
class Guest(unittest.TestCase):
    def test_return_then_continue(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            dtb = root / "synthetic.dtb"
            dtb.write_bytes(compile_tree(DTS))
            (root / "iomem.txt").write_text(IOMEM)
            amaro.reading_room(root, dtb, amaro.DEMO_SHELF[:1], ram_shelf=True)
            sha = hashlib.sha256((root / "reader.elf").read_bytes()).hexdigest()
            result = trial.run(amaro.QEMU, dtb, root)
        self.assertEqual(result["simulation"], "passed")
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["isolated_mmio_events"], 0)
        self.assertEqual(result["isolated_resets"], 0)
        self.assertTrue(result["isolated_protected_windows_unchanged"])
        self.assertNotIn("/", json.dumps(result))
        self.assertEqual([row["base"] for row in result["placements"]], [BASE, 0x47FE0000])
        digests = set()
        for row in result["placements"]:
            self.assertFalse(row["physical_ownership_verified"])
            self.assertEqual(row["trace_control_reads"], 1)
            self.assertEqual(row["cases"], {"retry": [4, 0, 0], "undefined": [4, 10, 0],
                                           "declined": [4, 10, 7], "header": [4, 6, 6],
                                           "timer": [4, 7, 7]})
            after = row["continuation"]
            self.assertEqual(after["reader_sha256"], sha)
            self.assertEqual(after["codes"], [4, 10, 0])
            self.assertEqual(after["outcome"], "read, sleep, wake, exit")
            self.assertEqual(after["mmc_events"], 0)
            digests.update((row["normal_sha256"], row["fault_sha256"], after["caller_sha256"]))
        self.assertEqual(len(digests), 6)


if __name__ == "__main__":
    unittest.main()
