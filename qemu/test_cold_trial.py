"""Independent cold VM and media checks, using a synthetic device tree."""
import hashlib
import json
import mmap
import socket
import struct
import time
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import (battery, cold_reader, cold_store, cold_trial, commit_trial, high_isolation,
                  entry_audit, high_trial, native_image, ram_shelf, shelf_trial, slot_map, slot_trial, slot_watch)
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM
from qemu.test_retained import pack, volume


class Protocol(unittest.TestCase):
    def test_mac_monitor_waits_for_complete_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            record = slot_trial.SCRATCH - slot_trial.RAM
            with (path / "ram").open("x+b", buffering=0) as file:
                file.truncate(1 << 30)
                with patch.object(battery, "sample", return_value=battery.MAGIC | 37) as sample:
                    with cold_reader.monitor(path, interval=.005):
                        for data in ((0, 0, 0, 0), (1, 1, 1, 0), (1, 1, 1, 3),
                                     (1, 5, 5, 1), (2, 1, 1, 2)):
                            file.seek(record + 16)
                            file.write(struct.pack("<4I", *data))
                            time.sleep(.02)
                        sample.assert_not_called()
                        file.seek(record + 16)
                        file.write(struct.pack("<4I", 1, 1, 1, 2))
                        for _ in range(100):
                            file.seek(0x06400000)
                            if file.read(4) == struct.pack("<I", battery.MAGIC | 37):
                                break
                            time.sleep(.01)
                        else:
                            self.fail("No charge update after handoff")
                    file.seek(battery.OFFSET)
                    self.assertEqual(file.read(4), bytes(4))
                    count = sample.call_count
                    time.sleep(.02)
                    self.assertEqual(sample.call_count, count)

    def test_drive_rejections(self):
        expected = dict(drv="raw", ro=False, cache={"no-flush": False},
                        image={"virtual-size": 33280}, file="/dev/fdset/1")

        def device(**changes):
            return dict(qdev="/machine/journal", inserted=expected | changes)

        cold_trial._guard(lambda _: [device()])
        for drives in ([], [device(), device()], [dict(qdev="/machine/other")],
                       [device(drv="other")], [device(ro=True)], [device(cache={"no-flush": True})],
                       [device(image={"virtual-size": 32768})], [device(file="other")]):
            with self.subTest(devices=drives), self.assertRaises(RuntimeError):
                cold_trial._guard(lambda _: drives)

    def test_command_order(self):
        reads = [(0, 1), (1, 1)]
        self.assertEqual(cold_trial._ops(2, [], None), reads + [(2, 1), (3, 1)])
        self.assertEqual(cold_trial._ops(1, [1, 2], None),
                         reads * 2 + [(0, 2)] + reads * 2 + [(1, 2)] + reads)
        for fault in ("cut", "fail"):
            self.assertEqual(cold_trial._ops(1, [4], fault), reads * 2 + [(1, 2)])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "Requires the amaro32 simulator and macOS fonts")
class Guest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas, cls.metrics = amaro.room.fonts(amaro.OUT)
        cls.tree = compile_tree(DTS)
        cls.elf = amaro.compile_micro("sim-journal", atlas=cls.atlas, offline=True)
        cls.digest = hashlib.sha256(cls.elf).hexdigest()

    def test_mac_gauge_on_relocated_reader(self):
        low = battery.MAGIC | battery.DISCHARGING | 3
        charged = battery.MAGIC | battery.CHARGING | 68
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp, patch.object(
                battery, "sample", return_value=low) as sample:
            root = Path(tmp).absolute()
            plain = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], self.metrics, root))
            reader = cold_reader.Reader.build(root, self.tree, IOMEM, plain, mac_battery=True)
            sample.assert_called_once_with()
            with reader.boot(amaro.QEMU, root / "state") as (args, store, folder, before):
                left, right = socket.socketpair()
                args += ["-S", "-qmp", "stdio", "-display", "none", "-chardev",
                         f"socket,id=uart,fd={right.fileno()}", "-serial", "chardev:uart"]
                with (left, right, (folder / "ram").open("rb") as file,
                      mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as ram,
                      subprocess.Popen(args, pass_fds=(*store.fds, right.fileno()),
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       bufsize=0) as vm):
                    right.close()
                    try:
                        qmp = entry_audit.Monitor(vm, seconds=15).command
                        cold_trial._guard(qmp)
                        cold_trial._check(ram, before, reader, "paused")
                        console = commit_trial.Console(left)
                        qmp("cont")
                        slot_watch._home(console, reader.records)
                        self.assertEqual(struct.unpack_from("<I", ram, 0x06400000)[0], low)
                        home = high_trial._screen(qmp, ram, folder / "frame.ppm")
                        console.expect(b"POWER standby low-battery", b"r")
                        sample.return_value = charged
                        with cold_reader.monitor(folder, interval=.01):
                            for _ in range(100):
                                if struct.unpack_from("<I", ram, 0x06400000)[0] == charged:
                                    break
                                time.sleep(.01)
                            else:
                                self.fail("Missing simulated charge transition")
                            console.quiet(.04)
                            console.expect(b"POWER cover closed", b"{")
                            console.expect(b"POWER resumed", b"}")
                            self.assertEqual(high_trial._screen(qmp, ram, folder / "frame.ppm"), home)
                            console.expect(b"JOURNAL durable book=1 generation=1", b"r")
                            console.screen(1)
                            cold_trial._check(ram, before, reader, "running")
                            console.expect(b"DONE micro", b"q")
                            self.assertEqual(vm.wait(timeout=4), 0)
                    finally:
                        if vm.poll() is None:
                            vm.kill()
                            vm.wait(timeout=4)

    def test_profile_identity_and_shelf(self):
        plain = pack(volume())
        shelf, _ = cold_store.prepare(plain)
        self.assertEqual(native_image.audit(self.elf, ram_shelf=True, high=True,
                                            store=True)["profile"], "sim-journal")
        self.assertEqual(len(slot_map.prepare(self.tree, IOMEM, shelf, self.elf, store=True)), 3 << 20)
        standard = amaro.compile_micro("high-ram", atlas=self.atlas, offline=True)
        for data, image, mode in ((shelf, standard, True), (shelf, standard, False),
                                  (plain, self.elf, True), (plain, self.elf, False)):
            with self.assertRaises(ValueError):
                slot_map.prepare(self.tree, IOMEM, data, image, store=mode)
        for high, store in ((False, True), (True, False)):
            with self.assertRaises(ValueError):
                native_image.audit(self.elf, ram_shelf=True, high=high, store=store)
        marker = native_image.STORE_MARKER
        for image in (self.elf.replace(marker, bytes(len(marker))), self.elf + marker):
            with self.assertRaises(ValueError):
                native_image.audit(image, ram_shelf=True, high=True, store=True)

    def test_simulated_profile_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            elf, tree, iomem = root / "reader", root / "tree", root / "resources"
            elf.write_bytes(self.elf)
            tree.write_bytes(self.tree)
            iomem.write_text(IOMEM)
            identity = json.loads(subprocess.check_output([
                sys.executable, "-m", "qemu.native_image", "--sim-journal", "--json", elf]))
            self.assertEqual(identity["profile"], "sim-journal")
            args = [sys.executable, "-m", "qemu.ram_map", "--sim-journal", "--elf", elf,
                    "--dtb", tree, "--shelf-size", str(len(pack(volume())))]
            missing = subprocess.run(args, capture_output=True, text=True, timeout=15)
            self.assertEqual(missing.returncode, 2)
            self.assertIn("--sim-journal requires --iomem", missing.stderr)
            report = json.loads(subprocess.check_output([*args, "--iomem", iomem]))
            self.assertEqual(report["segments"], identity["segments"])
            self.assertFalse(report["hardware_ready"])

    def test_mapping_faults_before_access(self):
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            report = high_isolation.run(amaro.QEMU, self.tree, IOMEM, pack(volume()),
                                        Path(tmp), store=True)
        self.assertEqual(report["reader_sha256"], self.digest)
        self.assertEqual(report["rejected_mmio_events"], 0)
        self.assertEqual(len(report["rejected"]), 28)
        for case in ("missing", "read_only", "cached", "executable", "peer", "alias", "mmc"):
            self.assertEqual(report["rejected"]["journal_device_" + case], 10)

    def test_changed_shelf_and_original_restart(self):
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            a, b, c = amaro.DEMO_SHELF
            old = ram_shelf.pack(amaro.room.shelf([a, b], self.metrics, root))
            new = ram_shelf.pack(amaro.room.shelf([c, a], self.metrics, root))
            result = shelf_trial.run(amaro.QEMU, self.tree, IOMEM, old, new, root)
        self.assertEqual(result["reader_sha256"], self.digest)
        self.assertEqual((result["cold_boots"], result["mmc_events"]), (4, 0))
        self.assertFalse(result["hardware_ready"] or result["physical_recovery_verified"])
        self.assertEqual((result["summary"]["saved"], result["summary"]["bookmarks"]), (1, 1))
        cases = result["cases"]
        for name, initial, final, slots in (
                ("original", [0, 0], [3, 2], [0, 1, 0, 2, 3]),
                ("changed", [0, 3], [1, 4], [0, 3]),
                ("reopen", [1, 4], [1, 4], []),
                ("rollback", [3, 2], [3, 2], [])):
            self.assertEqual((cases[name]["initial"], cases[name]["final"], cases[name]["slots"]),
                             (initial, final, slots))
        self.assertEqual(cases["original"]["after"], cases["rollback"]["after"])
        self.assertEqual(cases["changed"]["after"], cases["reopen"]["after"])
        self.assertIn("marked", cases["rollback"]["frames"])
        self.assertNotIn("marked", cases["reopen"]["frames"])

    def test_clean_and_forced_cold_restarts(self):
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            shelf = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], self.metrics, root))
            work = root / "cold"
            work.mkdir()
            report = cold_trial.run(amaro.QEMU, self.tree, IOMEM, shelf, work)
            self.assertEqual(list(work.iterdir()), [])
        self.assertNotIn("/", json.dumps(report))
        self.assertEqual(report["reader_sha256"], self.digest)
        self.assertEqual(report["simulation"], "passed")
        self.assertFalse(report["hardware_ready"] or report["physical_power_loss_verified"])
        self.assertEqual((report["storage_bytes"], report["mmc_events"]), (33280, 0))
        self.assertTrue(report["wake_restored"] and report["matched_reopened_frame"])
        self.assertTrue(report["retained_bank_unchanged"])
        self.assertEqual((report["page"], report["bookmarks"], report["final_generation"]), (2, 1, 5))
        self.assertEqual(report["cold_boots"], 6)
        expected = {
            "first_cut": (0, 0, 6, 1, 1, True, 64, True),
            "saved": (0, 3, 16, 3, 3, True, 0, False),
            "failed": (3, 3, 6, 1, 0, False, 0, True),
            "turn_cut": (3, 3, 6, 1, 1, True, 64, True),
            "repair": (3, 5, 12, 2, 2, False, 0, False),
            "reopen": (5, 5, 4, 0, 0, False, 0, False),
        }
        self.assertEqual(report["cases"].keys(), expected.keys())
        for case, row in report["cases"].items():
            self.assertEqual(tuple(row[k] for k in ("initial_generation", "final_generation",
                                                     "reads", "writes", "flushes", "abrupt_exit",
                                                     "partial_bytes", "warning")), expected[case])


if __name__ == "__main__":
    unittest.main()
