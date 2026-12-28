"""Evidence for recovery of a guest-owned progress bank, including interrupted writes."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import ram_shelf, retained, retained_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM
from qemu.test_retained import pack, volume


class Evidence(unittest.TestCase):
    def test_complete_bank_at_every_checkpoint(self):
        shelf = retained.prepare(pack(volume(), volume(b"Other")))
        for name in trial.CASES:
            p = trial.Progress(shelf, name)
            for stage, bank in (("paused", bytes(retained.SIZE)), ("late", p.before),
                                ("home", p.before), ("wake", p.after), ("exit", p.after)):
                p.check(stage, bank)
                for index in (0, 511, 512, 576, 1023, 1024, 32767):
                    damaged = bytearray(bank)
                    damaged[index] ^= 1
                    with self.subTest(case=name, at=stage, byte=index), self.assertRaises(RuntimeError):
                        p.check(stage, damaged)

    def test_recovery_alone_cannot_prove_an_interrupted_write(self):
        shelf = retained.prepare(pack(volume()))
        saved = trial.Progress(shelf, "bookmark_saved")
        cut = trial.Progress(shelf, "turn_cut")
        self.assertEqual(retained.inspect(shelf, saved.before)[0]["slots"], [3, 2])
        self.assertEqual(retained.inspect(shelf, cut.before)[0]["slots"], [3, None])
        self.assertEqual(saved.before[:512], cut.before[:512])
        self.assertEqual(saved.after, cut.after)
        with self.assertRaises(RuntimeError):
            cut.check("late", saved.before)
        with self.assertRaises(RuntimeError):
            saved.check("home", cut.before)
        with self.assertRaises(RuntimeError):
            trial.Progress(shelf, "first_cut").check("home", bytes(retained.SIZE))


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class Guest(unittest.TestCase):
    def test_watchdog_progress_without_host_writes(self):
        atlas, metrics = amaro.room.fonts(amaro.OUT)
        reader = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], metrics, root))
            work = root / "cases"
            work.mkdir()
            result = trial.run(amaro.QEMU, compile_tree(DTS), IOMEM, shelf, work)
            self.assertEqual(list(work.iterdir()), [])
        self.assertEqual(result["reader_sha256"], hashlib.sha256(reader).hexdigest())
        self.assertEqual(len({result["reader_sha256"], *result["candidates"].values()}), 4)
        self.assertEqual(result["start"], 0x49800000)
        self.assertNotIn("/", json.dumps(result))
        for key in ("hardware_ready", "cold_persistence_verified", "host_reload",
                    "storage_devices", "mmc_events"):
            self.assertFalse(result[key])
        expected = {"first_cut": (0, 3, 1, 8), "bookmark_saved": (3, 5, None, 10),
                    "turn_cut": (3, 5, 4, 11)}
        self.assertEqual(result["cases"].keys(), expected.keys())
        for name, row in result["cases"].items():
            with self.subTest(case=name):
                self.assertEqual(row["completed_decisions"], [5, 1])
                self.assertEqual(row["selected"], "fallback")
                self.assertEqual(row["checkpoints"], ["paused", "late", "home", "wake", "exit"])
                self.assertEqual(row["resets"], 1)
                self.assertEqual(row["expirations"], 1)
                self.assertTrue(row["request_cleared"] and row["wake_restored"])
                self.assertEqual(row["bank_verified_bytes"], 32768)
                self.assertEqual((row["page"], row["bookmarks"]), (2, 1))
                self.assertEqual(row["matched_bookmark"], name != "first_cut")
                self.assertEqual((row["recovered_generation"], row["final_generation"],
                                  row["interrupted_generation"], row["screens"]), expected[name])


if __name__ == "__main__":
    unittest.main()
