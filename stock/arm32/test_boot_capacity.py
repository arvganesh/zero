"""Offline PW7 boot area checks using generated metadata and an optional saved report."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from stock.arm32 import boot_capacity, layout, test_layout


BOOT = ("DEVICE mmcblk0boot0 dev=252:16 ro=1 start=? sectors=8192\nDEVNAME=mmcblk0boot0",
        "DEVICE mmcblk0boot1 dev=252:32 ro=1 start=? sectors=8192\nDEVNAME=mmcblk0boot1")
RPMB = "DEVICE mmcblk0rpmb dev=252:48 ro=0 start=? sectors=8192\nDEVNAME=mmcblk0rpmb"
EXPECTED = dict(area_sectors=[8192, 8192], sector_bytes=512,
                area_bytes=[4194304, 4194304], read_only=[True, True],
                user_area_bytes=15_758_000_128)


class BootCapacity(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private-test-name"
        self.text = test_layout.reports()[1].replace(BOOT[0], "\n".join((*BOOT, RPMB)))

    def reject(self, text):
        self.path.write_text(text)
        with self.assertRaises(ValueError) as error:
            boot_capacity.audit(self.path)
        self.assertNotIn(str(self.path), str(error.exception))
        self.assertNotIn("private-test", str(error.exception))

    def test_distinct_address_spaces_and_units(self):
        self.path.write_text(self.text)
        report = boot_capacity.audit(self.path)
        self.assertEqual(report, EXPECTED)
        self.assertNotIn("private-test", json.dumps(report))
        self.assertNotIn(str(self.path), json.dumps(report))

    def test_sysfs_read_only_is_independent_of_node_mode(self):
        for mode in ("brw-rw---- 660", "br-------- 400"):
            node = f"{mode} root disk 0 6 /dev/mmcblk0boot0"
            text = self.text.replace(BOOT[0], BOOT[0] + "\n" + node)
            self.path.write_text(text)
            self.assertEqual(boot_capacity.audit(self.path), EXPECTED)
            self.reject(text.replace("ro=1", "ro=0", 1))

    def test_missing_duplicate_and_misplaced_entries(self):
        for n, entry in enumerate(BOOT):
            header, name = entry.splitlines()
            for bad in ("", header, name, entry + "\n" + entry, entry + "\n" + name,
                        name + "\n" + header, header + "\nDEVNAME=mmcblk0rpmb",
                        entry.replace(f"boot{n}", "boot2"), entry.replace(f"boot{n}", f"boot{1-n}")):
                with self.subTest(n=n, bad=bad):
                    self.reject(self.text.replace(entry, bad))
        self.reject(self.text.replace(RPMB, RPMB + "\nDEVNAME=mmcblk0boot1"))
        self.reject(self.text.replace(RPMB, RPMB + "\nDEVICE loop0 dev=252:16 ro=0 start=? sectors=1"))

    def test_report_must_match_exact_device_and_partition_geometry(self):
        for before, after in (("dev=252:0 ", "dev=251:0 "), ("dev=252:8 ", "dev=252:28 "),
                              ("dev=252:16", "dev=252:32"), ("dev=252:32", "dev=251:32"),
                              ("dev=252:16", "dev=252:016"), ("dev=252:48", "dev=252:16"),
                              ("sectors=30777344", "sectors=30777345"), ("start=2048", "start=2049"),
                              ("PARTNAME=kernel", "PARTNAME=private-test-data"),
                              ("END PW7 partition metadata", "")):
            self.assertIn(before, self.text)
            with self.subTest(before=before, after=after):
                self.reject(self.text.replace(before, after, 1))
        for area in BOOT:
            for before, after in (("ro=1", "ro=?"), ("ro=1", "ro=2"), ("ro=1", "ro=1 ro=0"),
                                  ("start=?", "start=0"), ("8192", "08192"), ("8192", "16384"),
                                  ("8192", "8192 "), ("8192", "4194304"), ("DEVNAME=", " DEVNAME=")):
                with self.subTest(area=area, before=before, after=after):
                    self.reject(self.text.replace(area, area.replace(before, after)))

    def test_input_must_be_a_bounded_regular_file(self):
        with self.assertRaises(ValueError):
            boot_capacity.audit(self.path)
        for bad in ("", self.text + " " * 65536, "\0" + self.text, self.text + "é"):
            self.reject(bad)
        source = self.path.with_name("source")
        self.path.rename(source)
        source.write_text(self.text)
        self.path.symlink_to(source)
        with self.assertRaises(ValueError):
            boot_capacity.audit(self.path)
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaises(ValueError):
            boot_capacity.audit(self.path)

    @unittest.skipUnless(layout.PARTITIONS.is_file(), "requires the saved local partition report")
    def test_saved_report(self):
        self.assertEqual(boot_capacity.audit(), EXPECTED)


if __name__ == "__main__":
    unittest.main()
