"""Check the offline AO5 layout audit with synthetic reports and no devices."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stock.arm32 import layout


LABELS = "kernel wfm reserved0 reserved1 persist miscdata snapshot system cache userdata".split()
EDGES = (2048, 28672, 45056, 47104, 49152, 1097728, 1130496, 3227648,
         5849088, 6897664, 30777311)


def reports():
    stock = ["InkLab stock test 1", "private-test-data", "/sys/block/mmcblk0/size 30777344",
             "/sys/block/mmcblk0/queue/logical_block_size 512"]
    detail = ["PW7 partition metadata v1", "private-test-data",
              "DEVICE mmcblk0 dev=252:0 ro=0 start=? sectors=30777344",
              "DEVNAME=mmcblk0",
              "DEVICE mmcblk0boot0 dev=252:16 ro=1 start=? sectors=8192",
              "DEVNAME=mmcblk0boot0"]
    for i in sorted(range(1, 11), key=str):
        start, size = EDGES[i - 1], EDGES[i] - EDGES[i - 1]
        stock.append(f"partition mmcblk0p{i} {start} {size}")
        detail.extend([f"DEVICE mmcblk0p{i} dev=252:{i} ro=0 start={start} sectors={size}",
                       f"DEVNAME=mmcblk0p{i}", f"PARTN={i}", f"PARTNAME={LABELS[i - 1]}"])
    stock.append("END InkLab")
    detail.append("END PW7 partition metadata")
    return "\n".join(stock), "\n".join(detail)


class Layout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stock = self.root / "stock"
        self.detail = self.root / "detail"
        self.csv = self.root / "layout.csv"
        self.csv.write_bytes(layout.CSV.read_bytes())

    def audit(self):
        return layout.audit(self.csv, stock_report=self.stock, partition_report=self.detail)

    def test_defaults_with_or_without_private_reports(self):
        result = layout.audit()
        for key, path in [("stock_report", layout.STOCK), ("partition_report", layout.PARTITIONS)]:
            self.assertEqual(result["witnesses"][key], "matched" if path.exists() else "missing")
        self.assertFalse(result["compatible"])

    def test_independent_optional_witnesses(self):
        stock, detail = reports()
        for have_stock, have_detail in [(False, False), (True, False), (False, True), (True, True)]:
            with self.subTest(stock=have_stock, detail=have_detail):
                if have_stock:
                    self.stock.write_text(stock)
                else:
                    self.stock.unlink(missing_ok=True)
                if have_detail:
                    self.detail.write_text(detail)
                else:
                    self.detail.unlink(missing_ok=True)
                result = self.audit()
                self.assertEqual(result["witnesses"], {
                    "stock_report": "matched" if have_stock else "missing",
                    "partition_report": "matched" if have_detail else "missing",
                })
                self.assertNotIn("private-test-data", json.dumps(result))
                self.assertNotIn(str(self.root), json.dumps(result))
                self.assertFalse(result["compatible"])
                self.assertFalse(result["writable_space_verified"])

    def test_full_image_and_two_volume_risks_are_distinct(self):
        result = self.audit()
        self.assertEqual((result["physical_count"], result["simulated_count"]), (10, 2))
        self.assertEqual(result["labels"], dict(enumerate(LABELS, 1)))
        self.assertEqual(result["sector_bytes"], 512)
        self.assertEqual(result["physical_sectors"], 30_777_344)
        self.assertEqual(result["physical_bytes"], 15_758_000_128)
        self.assertEqual(result["simulated_bytes"], 16 << 30)
        self.assertEqual(result["overflow_bytes"], 1_421_869_056)
        self.assertEqual(result["overlap_bytes"]["boot container"], {8: 4 << 20})
        book = result["overlap_bytes"]["book volume"]
        self.assertEqual(set(book), set(range(1, 9)))
        self.assertEqual(book[2], 8 << 20)
        self.assertEqual(sum(book.values()), 2 << 30)
        full = result["full_image"]
        self.assertFalse(full["fits_capacity"])
        self.assertTrue(full["includes_partition_metadata"])
        self.assertTrue(full["spans_all_partitions"])
        self.assertEqual(full["overlap_bytes"], {
            i: (EDGES[i] - EDGES[i-1]) * 512 for i in range(1, 11)
        })
        self.assertEqual(result["unpartitioned"], [
            dict(first_sector=0, end_sector_exclusive=2048, sector_count=2048, bytes=1 << 20),
            dict(first_sector=30777311, end_sector_exclusive=30777344, sector_count=33, bytes=16896),
        ])
        self.assertEqual(full["unpartitioned_bytes"] + sum(full["overlap_bytes"].values()),
                         result["physical_bytes"])

    def test_capacity_alone_never_confers_compatibility(self):
        for sectors in [30_777_344, 5_000_000]:
            with patch.object(layout.book_image, "SECTORS", sectors):
                result = self.audit()
            self.assertTrue(result["full_image"]["fits_capacity"])
            self.assertEqual(result["overflow_bytes"], 0)
            self.assertFalse(result["compatible"])
            self.assertFalse(result["writable_space_verified"])
            self.assertEqual(result["full_image"]["spans_all_partitions"], sectors == 30_777_344)
        for field, value in [("SECTOR", 4096), ("SECTORS", 100), ("MAX_FIT", 513), ("BOOT", 1)]:
            with patch.object(layout.book_image, field, value), self.assertRaises(ValueError):
                self.audit()

    def test_strict_csv_and_all_redundant_fields(self):
        rows = self.csv.read_text().splitlines()
        variants = [rows[1:], rows[:-1], rows + [rows[-1]], rows[:1] + rows[:1] + rows[1:],
                    [rows[0] + ",unexpected", *rows[1:]], [rows[0], *reversed(rows[1:])]]
        for col in range(5):
            fields = rows[1].split(",")
            fields[col] = "p11" if not col else str(int(fields[col]) + 1)
            variants.append([rows[0], ",".join(fields), *rows[2:]])
        # Self-consistent arithmetic and a non-overlapping inventory, but a
        # different measured location. The canonical reference must catch it.
        variants.append([rows[0], "p1,2049,28672,26623,13630976", *rows[2:]])
        for variant in variants:
            self.csv.write_text("\n".join(variant))
            with self.assertRaises(ValueError):
                self.audit()

    def test_mismatched_witnesses_fail_without_private_output(self):
        stock, detail = reports()
        for path, text, changes in [
            (self.stock, stock, [
                ("InkLab stock test 1", "wrong"), ("END InkLab", ""),
                ("30777344", "30777345"), ("logical_block_size 512", "logical_block_size 4096"),
                ("partition mmcblk0p1 2048 26624", ""),
                ("2048 26624", "2048 26624\npartition mmcblk0p1 2048 26624"),
                ("2048 26624", "2049 26623"),
            ]),
            (self.detail, detail, [
                ("PW7 partition metadata v1", "wrong"), ("END PW7 partition metadata", ""),
                ("sectors=30777344", "sectors=30777343"), ("start=2048", "start=2049"),
                ("sectors=26624", "sectors=26623"), ("DEVNAME=mmcblk0p8", "DEVNAME=mmcblk0p7"),
                ("PARTN=8", "PARTN=7"), ("PARTNAME=kernel", "PARTNAME=private-test-data"),
                ("PARTNAME=wfm", ""), ("PARTN=2", "PARTN=2\nPARTN=2"),
                ("DEVICE mmcblk0p9", "DEVICE mmcblk0p11"),
            ]),
        ]:
            for old, new in changes:
                self.assertIn(old, text)
                path.write_text(text.replace(old, new, 1))
                with self.assertRaises(ValueError) as error:
                    self.audit()
                self.assertNotIn("private-test-data", str(error.exception))
                self.assertNotIn(str(self.root), str(error.exception))
            path.write_text(text)

    def test_invalid_sources_do_not_become_missing_witnesses(self):
        for path in (self.csv, self.stock, self.detail):
            original = path.read_bytes() if path.exists() else None
            for payload in (b"", b"x" * 65537, b"\xff", b"\0"):
                path.write_bytes(payload)
                with self.assertRaises(ValueError):
                    self.audit()
            path.unlink()
            path.symlink_to(self.root / "missing")
            with self.assertRaises(ValueError):
                self.audit()
            path.unlink()
            path.mkdir()
            with self.assertRaises(ValueError):
                self.audit()
            path.rmdir()
            os.mkfifo(path)
            with self.assertRaises(ValueError):
                self.audit()
            path.unlink()
            if original is not None:
                with self.assertRaises(ValueError):
                    self.audit()
                path.write_bytes(original)
        self.detail.symlink_to(self.csv)
        with self.assertRaises(ValueError):
            self.audit()
        parent = self.root / "alias"
        parent.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            layout.audit(parent / self.csv.name, stock_report=None, partition_report=None)


if __name__ == "__main__":
    unittest.main()
