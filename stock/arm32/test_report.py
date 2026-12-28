"""Check layout comparisons against the saved AO5 partition measurements."""
import csv
import unittest
from stock.arm32.report import ROOT, geometry, overlaps, summarize


class TestReport(unittest.TestCase):
    def test_measured_layout(self):
        with (ROOT / "qemu/ao5-emmc.csv").open() as source:
            rows = list(csv.DictReader(source))
        self.assertEqual(len(rows), 10)
        fields = ["/sys/block/mmcblk0/size 30777344"]
        for row in rows:
            start, count = int(row["first_sector"]), int(row["sector_count"])
            self.assertEqual(start + count, int(row["end_sector_exclusive"]))
            self.assertEqual(count * 512, int(row["bytes"]))
            fields.append(f"partition mmcblk0{row['partition']} {start} {count}")
        total, parts = geometry(fields)
        self.assertEqual(total * 512, 15758000128)
        collisions = overlaps(parts)
        self.assertEqual(collisions["boot container"], {8: 4194304})
        self.assertEqual(set(collisions["book volume"]), set(range(1, 9)))
        self.assertEqual(collisions["book volume"][2], 8388608)

    def test_duplicate_overlapping_and_out_of_bounds(self):
        for index, lo, size in [(1, 50, 10), (2, 49, 10), (2, 50, 51), (2, 50, 0)]:
            with self.subTest(index=index, lo=lo, size=size), self.assertRaises(ValueError):
                geometry(["/sys/block/mmcblk0/size 100", "partition mmcblk0p1 1 49",
                          f"partition mmcblk0p{index} {lo} {size}"])

    def test_disabled_and_missing(self):
        reference = "".join(f"PAGE {i} 1234\n" for i in range(1, 9))
        result = summarize("InkLab stock test 1\n# CONFIG_KEXEC is not set\n"
                           "Permission denied\nReader exit 126\nEND InkLab", reference)
        self.assertIn("CONFIG_KEXEC disabled", result)
        self.assertIn("CONFIG_KEXEC_FILE unknown", result)
        self.assertIn("exit 126", result[-1])


if __name__ == "__main__":
    unittest.main()
