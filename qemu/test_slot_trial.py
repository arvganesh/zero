"""Positive and negative evidence for the headless amaro32 slot rehearsal."""
import hashlib
import json
import mmap
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import ram_shelf, slot_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM


def fixture(name):
    return trial._inputs(name, bytes(trial.TREE_SIZE), bytes(ram_shelf.CAPACITY),
                         bytes(trial.SIZE), {"normal": b"A" * trial.SIZE})


class Validation(unittest.TestCase):
    def test_image_damage_does_not_reissue_request(self):
        good, bad = fixture("accepted"), fixture("changed_image")
        self.assertEqual(good.ticket, bad.ticket)
        self.assertNotEqual(good.trial, bad.trial)
        crc = zlib.crc32(good.trial)
        self.assertEqual(struct.unpack("<4I", bad.ticket)[1], crc)
        self.assertNotEqual(zlib.crc32(bad.trial), crc)
        self.assertEqual(fixture("absent").ticket, bytes(16))
        self.assertEqual(fixture("torn").ticket, good.ticket[:12] + bytes(4))
        for case in ("bad_tree", "bad_fallback", "bad_shelf"):
            damaged = fixture(case)
            self.assertEqual(damaged.ticket, good.ticket)
            for key in ("tree", "fallback", "shelf"):
                self.assertEqual(getattr(damaged, key) != getattr(good, key), case == "bad_" + key)

    def test_detect_stale_state_and_wrong_copy(self):
        data = fixture("accepted")
        base = trial.ACTIVE - trial.RAM
        scratch = trial.SCRATCH - trial.RAM
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory"
            before = trial._seed(path, data)
            with path.open("r+b") as f, mmap.mmap(f.fileno(), 0) as ram:
                def check(stage):
                    trial._check(ram, before, data, "accepted", stage)

                check("paused")
                ram[base] = 0
                with self.assertRaisesRegex(RuntimeError, "before admission"):
                    check("paused")
                ram[base:trial.END-trial.RAM] = bytes(trial.END-trial.ACTIVE)
                ram[base:base+(2<<20)] = data.trial[:2<<20]
                with self.assertRaisesRegex(RuntimeError, "selection history"):
                    check("home")
                struct.pack_into("<8I", ram, scratch, 0, 0, 0, 0, 1, 5, 5, 1)
                with self.assertRaisesRegex(RuntimeError, "trial marker"):
                    check("home")
                struct.pack_into("<I", ram, trial.MARK - trial.RAM, trial.STARTED)
                check("home")
                for addr in (0x46008000, 0x461FFFFF, 0x47400000, 0x47DFFFFF,
                             trial.SCRATCH + 32, trial.SCRATCH + 0x1C000,
                             trial.FALLBACK, trial.CANDIDATE, trial.RAM, 0x42FFFFFF,
                             0x44000000, 0x48FFFFFF):
                    i = addr - trial.RAM
                    ram[i] ^= 1
                    with self.subTest(addr=hex(addr)), self.assertRaises(RuntimeError):
                        check("exit")
                    ram[i] ^= 1

    def test_partial_copy_and_readback_require_exact_bytes(self):
        base = trial.ACTIVE - trial.RAM
        scratch = trial.SCRATCH - trial.RAM
        half = trial.SIZE // 2
        for name, stage in (("cut_copy", "interrupt"), ("bad_readback", "park")):
            data = fixture(name)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "memory"
                before = trial._seed(path, data)
                with path.open("r+b") as f, mmap.mmap(f.fileno(), 0) as ram:
                    ram[base+trial.SIZE:trial.END-trial.RAM] = bytes(trial.END-trial.ACTIVE-trial.SIZE)
                    if name == "cut_copy":
                        ram[scratch:scratch+32] = bytes(32)
                        ram[base:base+half] = data.trial[:half]
                    else:
                        struct.pack_into("<8I", ram, scratch, 0, 0, 0, 0, 1, 7, 7, 3)
                        ram[base:base+trial.SIZE] = trial._flip(data.trial, 0x8000)
                    trial._check(ram, before, data, name, stage)
                    for i in (base+0x8000, base+half-1, base+half, trial.END-trial.RAM-1):
                        ram[i] ^= 1
                        with self.subTest(name=name, offset=i), self.assertRaisesRegex(
                                RuntimeError, "incomplete copy"):
                            trial._check(ram, before, data, name, stage)
                        ram[i] ^= 1

    def test_unrecognized_injection_never_compiles(self):
        with patch.object(trial.subprocess, "run") as invoke, self.assertRaises(ValueError):
            trial._rom(None, b"", b"", b"", "unsupported")
        invoke.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class Guest(unittest.TestCase):
    def test_recovery_without_host_image_reload(self):
        atlas, metrics = amaro.room.fonts(amaro.OUT)
        original = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:1], metrics, root))
            work = root / "slots"
            work.mkdir()
            result = trial.run(amaro.QEMU, compile_tree(DTS), IOMEM, shelf, work)
            self.assertEqual(list(work.iterdir()), [])
        self.assertNotIn("/", json.dumps(result))
        self.assertEqual(result["simulation"], "passed")
        for key in ("storage_devices", "mmc_events", "host_reload", "hardware_ready",
                    "physical_recovery_verified", "physical_ownership_verified"):
            self.assertFalse(result[key])
        self.assertTrue(result["protected_bank_unchanged"] and result["sources_unchanged"])
        self.assertEqual(result["reader_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(len({*result["candidates"].values(), result["reader_sha256"]}), 4)

        expected = {
            "absent": ([1], 0), "torn": ([2], 0), "changed_image": ([4], 0),
            "accepted": ([5], 0), "idle_entry": ([5, 1], 1), "page_stall": ([5, 1], 1),
            "cut_ticket": ([2], 1), "cut_copy": ([1], 1), "bad_readback": ([7], 0),
            "bad_tree": ([8], 0), "bad_shelf": ([9], 0), "bad_fallback": ([6], 0),
        }
        self.assertEqual(result["cases"].keys(), expected.keys())
        for name, (history, resets) in expected.items():
            with self.subTest(case=name):
                row = result["cases"][name]
                park = name.startswith("bad_")
                self.assertEqual(row["completed_decisions"], history)
                self.assertEqual((row["resets"], row["expirations"]), (resets, resets))
                self.assertTrue(row["request_cleared"])
                self.assertEqual(row["diagnostic_rom"], name in ("cut_ticket", "cut_copy", "bad_readback"))
                self.assertEqual(row["selected"], "none" if park else
                                 "trial" if name == "accepted" else "fallback")
                self.assertEqual(row["parked"], park)
                self.assertEqual(row["wake_restored"], not park)
                self.assertEqual(row["screens"], 0 if park else 9 if name == "page_stall" else 6)
                self.assertEqual((row["page"], row["bookmarks"]), (None, None) if park else (2, 1))
                steps = {"idle_entry": "idle", "page_stall": "late",
                         "cut_ticket": "interrupt", "cut_copy": "interrupt"}
                mid = [steps[name]] if resets else []
                self.assertEqual(row["checkpoints"], ["paused", "park", "exit"] if park else
                                 ["paused", *mid, "home", "wake", "exit"])


if __name__ == "__main__":
    unittest.main()
