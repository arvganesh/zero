"""Generated trace checks, plus an opt-in stock emulator test."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qemu import stock_geometry as trial


START = b"""U-Boot 2019.04-example
ERROR: reserving fdt memory region failed (addr=5f000000 size=400000)
Starting kernel ...
[  0.000000] Booting Linux on physical CPU 0x0
[  0.000000] Linux version 5.15.41-lab126 (fixture)
[  0.900000] mmcblk0: mmc0:0001 QEMU!! 14.7 GiB
[  0.910000]  mmcblk0: p1 p2 p3 p4 p5 p6 p7 p8 p9 p10
[  0.920000] mmcblk0boot0: mmc0:0001 QEMU!! 8.00 MiB
[  0.930000] mmcblk0boot1: mmc0:0001 QEMU!! 8.00 MiB
[  1.000000] Run /init as init process
[  2.800000] loop0: detected capacity change from 0 to 23879647
[  2.900000] loop0: detected capacity change from 23879647 to 23879631
"""
ENTRY = b"""R00=00000000 R01=00000000 R02=44000000 R03=00000000
R04=00000000 R05=00000000 R06=00000000 R07=00000000
R08=00000000 R09=00000000 R10=00000000 R11=00000000
R12=00000000 R13=00000000 R14=00000000 R15=40008000
PSR=600001d3 -ZC- A NS svc32
"""


def io(offset, count=512, *, handle=1, write=False):
    op = "pwritev" if write else "preadv"
    return f"blk_co_{op} blk 0x{handle} bs 0x5 offset {offset} bytes {count} flags 0x0\n".encode()


SETUP = io(0, 65536, write=True, handle=2) + io(65536, 131072, write=True, handle=2)
BOOT = io(trial.P1.start, 512) + io(trial.P1.start + 512, 10658816 - 512)
SYSTEM = io(trial.P8.start, 4096)
HEADER = io(trial.P10.start + 8192, 4096)
UPDATE = io(trial.P10.start + 8192, 4096, write=True)


class Reports(unittest.TestCase):
    def test_distinguish_user_mount_and_system_mount(self):
        for formatted in [False, True]:
            uart = START + (trial.LOOP if formatted else trial.BLANK) + b"\n" + trial.MOUNT
            r = trial._serial(uart, formatted)
            self.assertTrue(r["init_started"] and r["dm0_mounted"] and r["reservation_warning"])
            self.assertEqual(r["user_store"], "mounted" if formatted else "mount failed")
            with self.assertRaises(RuntimeError):
                trial._serial(uart, not formatted)

    def test_exact_startup_evidence(self):
        good = START + trial.LOOP + b"\n" + trial.MOUNT
        for mutation in (START + good, good.replace(b"p9 p10", b"p9 p10 p11"), good.replace(b"p5 p6", b"p6 p5"),
                         good.replace(b"23879631", b"23879632"), good.replace(b"8.00 MiB", b"4.00 MiB"),
                         good.replace(b"Run /init", b"Run /other"), good + b"\nKernel panic",
                         good + b"\n" + trial.BLANK, START + trial.MOUNT + b"\n" + trial.LOOP):
            with self.assertRaises(RuntimeError):
                trial._serial(mutation, True)

    def test_mount_milestones_cannot_mask_storage_failure(self):
        for fault in (
                b"EXT4-fs error (device loop0): journal aborted",
                b"EXT4-fs (loop0): Remounting filesystem read-only",
                b"EXT4-fs error (device dm-0): ext4_find_entry: bad directory entry",
                b"EXT4-fs (loop0): Failed to load journal",
                b"Aborting journal on device loop0-8.",
                b"JBD2: Error -5 detected when updating journal superblock for loop0-8.",
                b"JBD2: Detected IO errors while flushing file data on loop0-8",
                b"Buffer I/O error on dev dm-0, logical block 3",
                b"blk_update_request: critical medium error, dev mmcblk0, sector 123",
                b"blk_update_request: I/O error, dev mmcblk0, sector 123",
                b"Buffer I/O error on dev mmcblk0p10, logical block 0, lost async page write",
                b"mmcblk0: error -110 transferring data, sector 123, nr 8"):
            line = b"[  3.000000] " + fault
            for store in (trial.LOOP, trial.BLANK):
                for rows in ((line, store, trial.MOUNT), (store, line, trial.MOUNT),
                             (store, trial.MOUNT, line)):
                    with self.subTest(fault=fault, store=store, position=rows.index(line)):
                        with self.assertRaisesRegex(RuntimeError, "storage failure"):
                            trial._serial(START + b"\r\n".join(rows), store == trial.LOOP)

    def test_known_warnings_and_blank_store_probe_are_not_disk_failures(self):
        warnings = (b"Trouble unmounting waveform partition\n"
                    b"EXT4-fs warning (device loop0): deprecated mount option\n"
                    b"EXT4-fs error (device loop01): unrelated volume\n"
                    b"Buffer I/O error on dev mmcblk01, logical block 0\n")
        for formatted in (False, True):
            store = trial.LOOP if formatted else b"EXT4-fs (loop0): Can't find ext4 filesystem\n" + trial.BLANK
            result = trial._serial(START + warnings + store + b"\n" + trial.MOUNT, formatted)
            self.assertTrue(result["reservation_warning"] and result["waveform_warning"])
            self.assertEqual(result["user_store"], "mounted" if formatted else "mount failed")

    def test_init_can_overlap_mmc_discovery_but_must_precede_loop_setup(self):
        lines = START.splitlines()
        init = next(line for line in lines if b"Run /init as" in line)
        lines.remove(init)
        lines.extend((trial.LOOP, trial.MOUNT))

        def at(index):
            return b"\n".join(lines[:index] + [init] + lines[index:])

        for i in range(5, 10):
            self.assertTrue(trial._serial(at(i), True)["init_started"])
            self.assertEqual(trial._init_position(at(i)), i - 5)
        for bad in (at(4), at(10), at(11), at(5) + b"\n" + init,
                    at(8) + b"\n/sbin/init.exe: error while loading shared libraries: libnih.so.1",
                    at(8) + b"\n/bin/sh: error while loading shared libraries: libstdc++.so.6",
                    at(8) + b"\nkinit: /sbin/init: No such file or directory",
                    at(8) + b"\nOops: fatal exception", at(8) + b"\nAttempted to kill init!",
                    at(8) + b"\nFailed to execute /init (error -2)"):
            with self.assertRaises(RuntimeError):
                trial._serial(bad, True)

    def test_mmc_branch_keeps_order_and_identity(self):
        lines = START.splitlines() + [trial.LOOP, trial.MOUNT]
        for first, second in ((5, 6), (6, 7), (7, 8), (6, 10), (10, 11), (11, 12), (12, 13)):
            altered = list(lines)
            altered[first], altered[second] = altered[second], altered[first]
            with self.subTest(first=first), self.assertRaises(RuntimeError):
                trial._serial(b"\n".join(altered), True)
        for index in range(3, len(lines)):
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                trial._serial(b"\n".join(lines + [lines[index]]), True)

    def test_snapshot_setup_excluded_from_guest_writes(self):
        rows = SETUP + BOOT + ENTRY + SYSTEM + HEADER
        self.assertEqual(trial._io(rows, False)["overlay_write_partitions"], [])
        for setup in [SETUP.replace(b"bs 0x5", b"bs 0x7"), SETUP.replace(b"blk 0x2", b"blk 0x1")]:
            self.assertEqual(trial._io(setup + rows[len(SETUP):], False)["overlay_write_partitions"], [])
        for setup in [b"", SETUP + SETUP, SETUP.replace(b"bytes 65536", b"bytes 512"),
                      SETUP.replace(b"blk 0x2", b"blk 0x3", 1)]:
            with self.assertRaises(RuntimeError):
                trial._io(setup + rows[len(SETUP):], False)
        self.assertEqual(trial._io(rows + UPDATE, True)["overlay_write_partitions"], [10])
        self.assertEqual(trial._io(rows + UPDATE, True)["kernel_read_bytes"], 10658807)
        with self.assertRaises(RuntimeError):
            trial._io(rows, True)
        with self.assertRaises(RuntimeError):
            trial._io(rows + UPDATE, False)

    def test_adjacent_pc_visits_form_a_single_handoff(self):
        second = ENTRY.replace(b"R03=00000000", b"R03=00000001")
        rows = SETUP + BOOT + ENTRY + second + SYSTEM + HEADER
        self.assertTrue(trial._io(rows, False)["stock_arm32_entry"])
        with self.assertRaises(RuntimeError):
            trial._io(SETUP + BOOT + ENTRY + SYSTEM + second + HEADER, False)

    def test_ambiguous_missing_or_out_of_bounds_io(self):
        body = BOOT + ENTRY + SYSTEM + HEADER
        for extra in [io(1), io(trial.SIZE), io(0, 0), io(trial.P1.start, write=True),
                      io(trial.P8.start, write=True), io(trial.P10.end - 512, 1024, write=True),
                      io(trial.P10.start, handle=3, write=True), SETUP,
                      b"blk_co_preadv broken\n", ENTRY]:
            with self.subTest(extra=extra), self.assertRaises(RuntimeError):
                trial._io(SETUP + body + extra, False)
        for mutation in [io(trial.P1.start, handle=2) + body, UPDATE + body, io(0, handle=3) + body,
                         body.replace(HEADER, io(trial.P10.start, 4096)),
                         body.replace(SYSTEM, b""), SYSTEM + body.replace(SYSTEM, b""),
                         body.replace(b"600001d3", b"60000110"), body.replace(b"R02=44", b"R02=41"),
                         body.replace(BOOT, io(trial.P1.start, 10658816 - 512)),
                         body.replace(BOOT, io(trial.P1.start) + io(trial.P1.start+1024, 10658816))]:
            with self.subTest(mutation=mutation), self.assertRaises(RuntimeError):
                trial._io(SETUP + mutation, False)

    def test_generated_media_only(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            disk = tmp / "synthetic.raw"
            different = tmp / "other.raw"
            different.touch()
            disk.symlink_to(different)
            for path in [disk, different]:
                with self.assertRaises(ValueError):
                    trial._command("qemu", tmp, path)
            disk.unlink()
            disk.touch()
            args = trial._command("qemu", tmp, disk)
            self.assertEqual(args[args.index("-drive")+1],
                             "file=synthetic.raw,format=raw,snapshot=on,if=sd,index=0")
            self.assertEqual(args[args.index("-nic")+1], "none")
            self.assertIn("device-profile=production", args[args.index("-M")+1])
            self.assertNotIn("-kernel", args)
            self.assertNotIn("-device", args)
            with patch.object(trial.shutil, "disk_usage") as space:
                space.return_value.free = 2 << 30
                with self.assertRaises(OSError):
                    trial._base(tmp, False)
            self.assertFalse((tmp / "tee.img").exists())

    def test_reference_check_rejects_wrong_bytes_and_links(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(trial, "SOURCE", root), patch.dict(trial.INPUTS,
                    {"rootfs.img": (3, "0"*64)}), tempfile.TemporaryFile() as dst:
                (root/"other").write_bytes(b"abc")
                f = root/"rootfs.img"
                f.symlink_to(root/"other")
                with self.assertRaises(ValueError):
                    trial._copy(f.name, dst)
                self.assertEqual(dst.tell(), 0)
                f.unlink()
                f.write_bytes(b"abc")
                with self.assertRaises(ValueError):
                    trial._copy(f.name, dst)


@unittest.skipUnless(os.getenv("ZERO_TEST_STOCK_GEOMETRY") == "1"
                     and os.getenv("ZERO_BELLATRIX_QEMU"), "requires local archived 5.20.3 and Bellatrix4")
class Stock(unittest.TestCase):
    def test_paired_disposable_systems(self):
        result = trial.run(os.environ["ZERO_BELLATRIX_QEMU"])
        self.assertEqual(result["user_area_bytes"], 15758000128)
        self.assertFalse(result["hardware_ready"])
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertEqual(result["recovery"], "unverified")
        self.assertEqual(result["temporary_boot"], "unverified")
        self.assertEqual(result["blank"]["user_store"], "mount failed")
        self.assertEqual(result["ext4"]["user_store"], "mounted")
        self.assertEqual(result["blank"]["overlay_write_partitions"], [])
        self.assertEqual(result["ext4"]["overlay_write_partitions"], [10])
        for key in ("blank", "ext4"):
            for flag in ("base_unchanged", "stock_arm32_entry", "init_started", "dm0_mounted",
                         "p8_read_after_entry", "p10_header_read"):
                self.assertTrue(result[key][flag])
        self.assertNotRegex(json.dumps(result), r"[a-f0-9]{64}|/|mmcblk0")


if __name__ == "__main__":
    unittest.main()
