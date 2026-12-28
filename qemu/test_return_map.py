"""Offline placement checks with synthetic AO5 reservations and Linux resources."""
import json
from pathlib import Path
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import return_map
from qemu.test_ram_map import IOMEM, tree


BASE_ADDRESS = 0x45800000


def with_children(*lines):
    return IOMEM.replace("5f400000-", "\n".join(lines) + "\n5f400000-")


class ReturnMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtb = tree()

    def test_simulator_pool_and_alignment(self):
        for base in (0x45600000, 0x45610000, BASE_ADDRESS, 0x47FE0000):
            result = return_map.validate(self.dtb, IOMEM, base)
            self.assertEqual(json.loads(json.dumps(result)), result)
            self.assertEqual(result["base"], base)
            self.assertEqual(result["end"], base + 0x20000)
            self.assertFalse(result["hardware_ready"])
            self.assertFalse(result["physical_ownership_verified"])
        for base in (False, None, "45800000", float(BASE_ADDRESS), -1, 0, 0x40000000,
                     0x40008000, 0x40200000, 0x41000000, 0x41800000, 0x43000000,
                     0x44000000, 0x44500000, 0x455F0000, 0x45600001, 0x45808000,
                     0x47FF0000, 0x48000000, 0x49000000, 0x7FFE0000, 1 << 64):
            with self.subTest(base=base), self.assertRaises(ValueError):
                return_map.validate(self.dtb, IOMEM, base)

    def test_named_resources_include_final_byte(self):
        for row in ("457fffff-45800000", "45800000-45800000", "45810001-45810001",
                    "4581ffff-45820000", "45700000-45900000"):
            text = with_children(f"  {row} : private-resource")
            with self.subTest(row=row), self.assertRaises(ValueError) as error:
                return_map.validate(self.dtb, text, BASE_ADDRESS)
            self.assertNotIn("private-resource", str(error.exception))
        text = with_children("  45700000-457fffff : private-resource",
                             "    457ffff0-457fffff : nested",
                             "  45820000-45820000 : other")
        report = return_map.validate(self.dtb, text, BASE_ADDRESS)
        self.assertNotIn("private-resource", json.dumps(report))

    def test_both_reservation_sources_and_boundaries(self):
        for point in (BASE_ADDRESS, BASE_ADDRESS + 1, BASE_ADDRESS + 0x1FFFF, 0x47FFFFFF):
            for dtb in (tree(reserve=f"/memreserve/ {point:#x} 1;"),
                        tree(extra=f"private-node {{ reg = <0 0x47000100 0 1 0 {point:#x} 0 1>; }};")):
                with self.subTest(point=point), self.assertRaises(ValueError) as error:
                    base = 0x47FE0000 if point == 0x47FFFFFF else BASE_ADDRESS
                    return_map.validate(dtb, IOMEM, base)
                self.assertNotIn("private-node", str(error.exception))
        dtb = tree(reserve="/memreserve/ 0x457fffff 1;",
                   extra="after { reg = <0 0x45820000 0 1>; };")
        return_map.validate(dtb, IOMEM, BASE_ADDRESS)

    def test_ambiguous_or_invalid_tree(self):
        for dtb in (None, "", b"", self.dtb[:39], self.dtb[:-1], bytes(0x80001),
                    tree(extra="dynamic { size = <0 1>; };"),
                    tree(reserve="/memreserve/ 0x44500000 1;"),
                    tree(reserve="/memreserve/ 0x44070000 1;"),
                    tree(replace=("pipeline_region", "other"))):
            with self.assertRaises(ValueError):
                return_map.validate(dtb, IOMEM, BASE_ADDRESS)

    def test_reject_ambiguous_resource_trees(self):
        for text in (IOMEM + IOMEM, IOMEM + "  45800000-45800001 : outside parent\n",
                     IOMEM.replace("  40008000", "40008000"),
                     IOMEM.replace("  40008000", "    40008000"),
                     IOMEM.replace("  41100000", "  40ffffff"),
                     with_children("  45600000-5effffff : duplicate bank"),
                     with_children("  45700000-4570ffff : Kernel code"),
                     with_children("  45700000-4570ffff : System RAM"),
                     with_children("  45700000-4570ffff : A", "  4570ffff-4571ffff : B"),
                     with_children("  45700000-4570ffff : A", "    45700000-45710000 : B"),
                     with_children("  45700000-4570ffff : A", "  45600000-4560ffff : B")):
            with self.assertRaises(ValueError):
                return_map.validate(self.dtb, text, BASE_ADDRESS)

    def test_reject_malformed_or_partial_maps(self):
        for text in (None, b"", "", IOMEM + "\n", IOMEM[:-5], "x" * ((1 << 20) + 1),
                     IOMEM.replace("45600000", "45600001"),
                     IOMEM.replace("40008000", "40008001"),
                     IOMEM.replace("Kernel data", "other"),
                     IOMEM.replace("System RAM", "system ram"),
                     "00000000-00000000 : masked\n" + IOMEM):
            with self.assertRaises(ValueError):
                return_map.validate(self.dtb, text, BASE_ADDRESS)
        for row in ("", "  45700000-45600000 : inverted", "  45700000-45700001 : ",
                    "  45700000-45700001 : bad\x00", "  45700000-45700001 : bad : second",
                    "  045700000-45700001 : excess", "  45700000-45700001 : bad\r",
                    "  45700000-45700001 : bad ", "  45700000-45700001 : bad\t",
                    "  45700000-45700001 : ü", " \t45700000-45700001 : indentation"):
            with self.assertRaises(ValueError):
                return_map.validate(self.dtb, with_children(row), BASE_ADDRESS)

    def test_local_capture_if_present(self):
        folder = BASE.parent / "pw7-diagnostics/live"
        dtb, iomem = folder / "hardware.dtb", folder / "iomem.txt"
        if not dtb.is_file() or not iomem.is_file():
            self.skipTest("Private saved map unavailable")
        for base in (0x45800000, 0x47FE0000):
            result = return_map.validate(dtb.read_bytes(), iomem.read_text(), base)
            self.assertFalse(result["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
