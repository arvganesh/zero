"""Synthetic loop and partition evidence for the saved AO5 user store."""
import json
from pathlib import Path
import tempfile
import unittest

from . import user_mount as mount
from .test_layout import reports


CAPACITY = ("loop0: detected capacity change from 0 to 23879647",
            "loop0: detected capacity change from 23879647 to 23879631")
MOUNTED = "EXT4-fs (loop0): mounted filesystem with ordered data mode. Opts: "
BOOT = (*CAPACITY, "INFO:Setup loop device /dev/loop0 for /dev/mmcblk0p10 + 8192",
        MOUNTED + ". Quota mode: none.", "INFO:Mounted /mnt-us (/dev/loop0) fs_type=ext4",
        *CAPACITY, MOUNTED + "errors=remount-ro. Quota mode: none.")
LOOP = "DEVICE loop0 dev=7:0 ro=0 start=? sectors=23879631"
MOUNTS = ["MOUNT /dev/loop/0 /mnt/userstore ext4 rw,",
          "MOUNT /dev/loop/0 /mnt/base-us ext4 rw,",
          "MOUNT fsp /mnt/us fuse.fsp rw,nosuid,nodev,noexec,"]


def log(events=BOOT):
    return "\n".join(f"[ {i:4d}.000123] {event}" for i, event in enumerate(events, 1))


def table():
    rows = reports()[1].splitlines()
    rows[-1:-1] = [LOOP, "DEVNAME=loop0", "MOUNTS", "MOUNT /dev/root / ext2 ro,", *MOUNTS]
    return "\n".join(rows)


class Witness(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.boot = Path(folder.name) / "private-test-data-log"
        self.part = Path(folder.name) / "private-test-data-table"

    def check(self):
        return mount.report(self.boot, self.part)

    def reject(self, dmesg, partitions):
        self.boot.write_text(dmesg)
        self.part.write_text(partitions)
        with self.assertRaises(ValueError) as error:
            self.check()
        self.assertNotIn("private-test-data", str(error.exception))
        self.assertNotIn(str(self.boot.parent), str(error.exception))

    def test_capture(self):
        self.boot.write_text(log((*BOOT[:3], "private-test-data", *BOOT[3:])))
        self.part.write_text(table())
        result = self.check()
        self.assertEqual(result, dict(
            capture="matched", partition=10, label="userdata", sector_bytes=512,
            partition_start=6897664, partition_sectors=23879647, offset_bytes=8192,
            loop_start=6897680, loop_sectors=23879631, end_sector_exclusive=30777311,
            filesystem="ext4", data_mode="ordered",
            mounts=dict(base_us="ext4", userstore="ext4", us="fuse.fsp", us_noexec=True),
            superblock_verified=False, features_verified=False, gpt_verified=False,
            hardware_ready=False))
        self.assertEqual(result["partition_sectors"] * result["sector_bytes"],
                         result["loop_sectors"] * result["sector_bytes"] + result["offset_bytes"])
        for value in ("private-test-data", "/", "loop0", "mmcblk"):
            self.assertNotIn(value, json.dumps(result))

    def test_missing_or_partial(self):
        self.assertEqual(self.check(), {"capture": "missing"})
        self.boot.write_text(log())
        with self.assertRaises(ValueError):
            self.check()
        self.boot.unlink()
        self.part.write_text(table())
        with self.assertRaises(ValueError):
            self.check()
        for i in range(len(BOOT)):
            with self.subTest(event=i):
                self.reject(log(BOOT[:i] + BOOT[i + 1:]), table())

    def test_inconsistent_loop_history(self):
        for old, new in ((" + 8192", " + 4096"), ("p10", "p4"), ("23879631", "23879630"),
                         ("23879647", "23879648"), ("ordered", "writeback"),
                         ("fs_type=ext4", "fs_type=vfat"), ("loop0", "loop1"),
                         ("   4.000123", "   2.000123")):
            with self.subTest(replacement=new):
                self.assertIn(old, log())
                self.reject(log().replace(old, new, 1), table())
        for other in ("loop0: detached", "INFO:Mounted /mnt-us (/dev/loop1) fs_type=vfat",
                      "loop0: detected capacity change from 23879631 to 0",
                      "INFO:Setup loop device /dev/loop1 for /dev/mmcblk0p10 + 512", BOOT[-1]):
            self.reject(log((*BOOT, other)), table())
        self.reject(log() + "\nloop0: malformed event", table())
        self.reject(log((*BOOT[:2], BOOT[3], BOOT[2], *BOOT[4:])), table())

    def test_ambiguous_devices_and_labels(self):
        for old, new in (("start=6897664", "start=6897665"), ("userdata", "private-test-data"),
                         ("PARTN=10", "PARTN=4"), ("dev=252:10", "dev=252:4"),
                         ("sectors=23879631", "sectors=23879647"),
                         ("DEVNAME=loop0", "DEVNAME=loop1"), ("dev=7:0", "dev=7:1"),
                         (LOOP, LOOP + "\n" + LOOP), ("MOUNTS", "MOUNTS\nMOUNTS"),
                         ("MOUNTS", "DEVICE loop2 dev=7:0 ro=0 start=? sectors=8\nMOUNTS"),
                         ("MOUNTS", ""), ("END PW7 partition metadata", "")):
            with self.subTest(replacement=new):
                self.assertIn(old, table())
                self.reject(log(), table().replace(old, new, 1))

    def test_contradictory_mounts(self):
        for entry in MOUNTS:
            self.reject(log(), table().replace(entry, ""))
            self.reject(log(), table().replace(entry, entry + "\n" + entry))
        for old, new in ((" ext4 ", " vfat "), ("/dev/loop/0", "/dev/mmcblk0p10"),
                         ("/dev/loop/0", "/dev/loop/1"), ("fuse.fsp", "ext4"),
                         ("nodev,noexec,", "nodev,"), ("rw,", "ro,"),
                         ("MOUNTS", "MOUNT /dev/loop/0 /mnt/us vfat rw,\nMOUNTS"),
                         ("MOUNTS", "MOUNTS\nMOUNT /dev/loop/0 /other ext4 rw,")):
            with self.subTest(replacement=new):
                self.reject(log(), table().replace(old, new, 1))

    def test_invalid_sources(self):
        self.part.write_text(table())
        for data in (b"", b"\0", b"\xff", b"x" * ((4 << 20) + 1)):
            self.boot.write_bytes(data)
            with self.assertRaises(ValueError):
                self.check()
        self.boot.unlink()
        self.boot.symlink_to(self.part)
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
