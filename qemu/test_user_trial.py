"""Check the filesystem boot contract independently of private device logs."""
import hashlib
import json
import mmap
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import amaro
from qemu import book_image, ram_shelf, storage_trial, user_fixture, user_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM


class Contract(unittest.TestCase):
    def test_backing_and_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            backing = Path(tmp) / "card"
            other = Path(tmp) / "other"
            backing.touch()
            other.touch()
            journal = dict(qdev="/machine/journal", inserted=dict(
                drv="raw", ro=False, cache={"no-flush": False},
                image={"virtual-size": 33280}, file="/dev/fdset/1"))
            snapshot = dict(drv="qcow2", backing_file_depth=1, backing_file=str(backing),
                            image={"virtual-size": book_image.SECTORS * 512})
            stats = dict(wr_bytes=0, wr_operations=0)

            def check(info=snapshot, counts=stats):
                replies = {"query-block": [dict(device="sd0", inserted=info), journal],
                           "query-blockstats": [dict(device="sd0", stats=counts)]}
                trial._guard(replies.__getitem__, SimpleNamespace(path=backing))

            check()
            for change in (dict(drv="raw"), dict(backing_file_depth=0),
                           dict(backing_file=str(other)), dict(image={"virtual-size": 512})):
                with self.subTest(change=change), self.assertRaises(RuntimeError):
                    check(snapshot | change)
            for key in stats:
                with self.assertRaisesRegex(RuntimeError, "received a write"):
                    check(counts=stats | {key: 1})

    def test_no_access_outside_filesystem(self):
        start = user_fixture.FS_LBA
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace"
            path.touch()
            for lba in (0, 2048, start - 16, start - 1, user_fixture.END_LBA - 1,
                        start + 8 * user_fixture.BLOCKS, user_fixture.END_LBA):
                fake = SimpleNamespace(order=(lba,), sectors={lba})
                with self.subTest(lba=lba), self.assertRaisesRegex(RuntimeError, "inspection plan"):
                    trial._trace(path, fake, "accepted", 0, 1)
            with self.assertRaisesRegex(RuntimeError, "partition data"):
                storage_trial.check_trace(b"", [start + 2])
            with self.assertRaisesRegex(RuntimeError, "commands"):
                storage_trial.check_commands(b"", [start + 2])

    def test_interrupted_copy_is_observed(self):
        images = SimpleNamespace(candidate=b"A"*trial.SIZE, payload=b"payload")
        offset = trial.ACTIVE - trial.RAM
        middle = offset + trial.SIZE//2
        stage = trial.STAGE - trial.RAM
        shelf = trial.SHELF - trial.RAM
        with mmap.mmap(-1, shelf + ram_shelf.CAPACITY) as ram, \
                patch.object(trial, "_protected", return_value=()):
            ram[offset:middle] = images.candidate[:trial.SIZE//2]
            ram[middle:offset+trial.SIZE] = (trial.POISON*2)[:trial.SIZE//2]
            ram[stage:stage+len(images.payload)] = images.payload
            ram[shelf:shelf+ram_shelf.CAPACITY] = trial.POISON*16

            def check():
                trial._check(ram, (bytes(16), ()), images, "cut_copy", "interrupt")

            check()
            for byte in (middle-1, middle, stage, shelf, trial.SCRATCH-trial.RAM):
                ram[byte] ^= 1
                with self.subTest(byte=byte), self.assertRaises(RuntimeError):
                    check()
                ram[byte] ^= 1


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "Requires the amaro32 simulator and macOS fonts")
class Guest(unittest.TestCase):
    def test_cold_boot_rejections_and_reset(self):
        atlas, metrics = amaro.room.fonts(amaro.OUT)
        tree = compile_tree(DTS)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], metrics, root))
            work = root / "trial"
            work.mkdir()
            report = trial.run(amaro.QEMU, tree, IOMEM, shelf, work)
            self.assertEqual(list(work.iterdir()), [])
        self.assertNotIn("/", json.dumps(report))
        for key, profile in (("reader_sha256", "sim-journal"), ("fallback_sha256", "high-ram")):
            elf = amaro.compile_micro(profile, atlas=atlas, offline=True)
            self.assertEqual(report[key], hashlib.sha256(elf).hexdigest())
        for key in ("hardware_ready", "physical_recovery_verified", "physical_filesystem_verified",
                    "gpt_verified_on_device", "partition_1_to_9_reads", "card_write_commands",
                    "snapshot_write_bytes"):
            self.assertFalse(report[key])
        self.assertTrue(report["source_unchanged"] and report["wake_restored"])
        self.assertEqual((report["recovered_page"], report["recovered_bookmarks"]), (2, 1))
        self.assertEqual(report["protected_prefix_bytes"], 8192)
        self.assertEqual(report["filesystem_start"], 6897680)
        self.assertEqual(report["records"], (len(shelf)-ram_shelf.HEADER)//ram_shelf.PAGE)
        cases = report["cases"]
        self.assertEqual(len(cases), 19)
        archived = cases["archive_format"]
        self.assertEqual(archived["decision"], 22)
        self.assertTrue(archived["header_check"]["archive_settings_match"])
        self.assertFalse(archived["header_check"]["demo_geometry_match"])
        self.assertFalse(archived["physical_device_verified"])
        self.assertFalse(archived["directory_policy_applied"])
        full = cases["accepted"]["sector_reads"]
        self.assertGreater(full, 89)
        for name, case in cases.items():
            with self.subTest(name=name):
                self.assertTrue(case["request_cleared"])
                self.assertEqual(case["resets"], int(name == "cut_copy"))
                target = ("trial" if name in ("accepted", "reopened")
                          else "none" if name == "bad_fallback" else "fallback")
                self.assertEqual(case["selected"], target)
                self.assertEqual(case["screens"] == 0, target == "none")
                loaded = name in ("accepted", "reopened", "cut_copy", "damaged_payload", "damaged_shelf")
                self.assertEqual(bool(case["payload_reads"]), loaded)
                self.assertEqual(case["sector_reads"] == full, loaded)
        for name, count in dict(absent=0, torn=0, bad_fallback=0, wrong_capacity=0,
                                bad_table=67, archive_format=69, dirty=69, incompatible=69, bad_root=88,
                                wrong_name=88, bad_inode=89, truncated=89).items():
            self.assertEqual(cases[name]["sector_reads"], count)


if __name__ == "__main__":
    unittest.main()
