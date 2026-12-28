"""Compile a real ARM32 probe at the two simulation bases and corrupt its ELF layout."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu.entry_audit import compile_arm
from qemu.native_image import ELF, PH, SH
from qemu.return_elf import audit

HERE = Path(__file__).resolve().parent
LOW, HIGH = 0x45800000, 0x47FE0000


def build(base, *, overflow=False):
    script = (HERE / "entry_probe.ld").read_text()
    script = (script.replace("0x40008000", hex(base))
              .replace("0x40014000", hex(base + 0x18000))
              .replace("0x40018000", hex(base + 0x1C000)))
    if overflow:
        # This still links below the stack. The independent code/data cap
        # must reject it despite consistent sections and program headers.
        script = script.replace(".data.rel.ro.*) }", f".data.rel.ro.*) . = {base + 0x14004:#x}; }}")
    with tempfile.TemporaryDirectory() as tmp:
        ld, elf = Path(tmp) / "probe.ld", Path(tmp) / "probe.elf"
        ld.write_text(script)
        compile_arm(HERE / "entry_probe.rs", elf, ld, "armv7a-none-eabi")
        return elf.read_bytes()


class ReturnElf(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = build(LOW)
        cls.header = ELF.unpack_from(cls.data)

    def test_linked_at_either_base(self):
        for base, data in ((LOW, self.data), (HIGH, build(HIGH))):
            with self.subTest(base=base):
                result = json.loads(json.dumps(audit(data, base)))
                self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(result["entry"], base)
                text, const, stack = result["segments"]
                self.assertEqual([s["flags"] for s in result["segments"]], ["RX", "R", "RW"])
                self.assertEqual(text["start"], base)
                self.assertLessEqual(text["end"], const["start"])
                self.assertLessEqual(const["end"], base + 0x14000)
                self.assertEqual((stack["start"], stack["end"]), (base + 0x18000, base + 0x1C000))
                self.assertEqual((stack["file_size"], stack["memory_size"]), (0, 16384))
                self.assertFalse(result["hardware_ready"])

    def test_reject_consistent_oversize_and_wrong_base(self):
        with self.assertRaisesRegex(ValueError, "extent"):
            audit(build(LOW, overflow=True), LOW)
        with self.assertRaises(ValueError):
            audit(self.data, HIGH)
        with self.assertRaises(ValueError):
            audit(build(LOW + 4096), LOW + 4096)

    def test_truncated_or_trailing_data(self):
        for data in (b"", self.data[:51], self.data[:100], self.data[:-1], self.data + b"\0"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                audit(data, LOW)

    def reject_changes(self, layout, start, changes):
        for index, field, value in changes:
            with self.subTest(index=index, field=field, value=value):
                data = bytearray(self.data)
                offset = start + index * layout.size
                row = list(layout.unpack_from(data, offset))
                self.assertNotEqual(row[field], value)
                row[field] = value
                layout.pack_into(data, offset, *row)
                with self.assertRaises(ValueError):
                    audit(data, LOW)

    def test_architecture_and_tables(self):
        self.reject_changes(ELF, 0, [
            (0, 0, b"\x7fELF\x02\x01\x01"), (0, 1, 3), (0, 2, 183), (0, 3, 0),
            (0, 4, LOW + 4), (0, 5, 32), (0, 6, 0xFFFFFFFC), (0, 7, 0x05000400),
            (0, 8, 48), (0, 9, 64), (0, 10, 6), (0, 11, 64), (0, 12, 65535), (0, 13, 3),
        ])

    def test_loads_and_auxiliary_headers(self):
        self.reject_changes(PH, self.header[5], [
            (0, 6, 7), (0, 7, 8), (0, 1, 0), (0, 3, LOW + 4), (0, 4, 0),
            (1, 0, 2), (1, 6, 6), (1, 1, 0x1000), (1, 2, LOW), (1, 5, 0xFFFFFFFF),
            (2, 4, 4), (2, 5, 0x4004), (2, 6, 7), (2, 2, LOW + 0x14000),
            (3, 0, 1), (3, 6, 7), (3, 5, 4), (4, 0, 1), (4, 6, 6), (4, 7, 1),
            (4, 1, 0x1000), (4, 4, 1), (4, 2, LOW),
        ])

    def test_sections_cannot_contradict_loads(self):
        self.reject_changes(SH, self.header[6], [
            (0, 0, 1), (1, 2, 7), (1, 5, 4), (2, 6, 0), (2, 5, 8), (3, 5, 4),
            (3, 3, LOW), (3, 8, 0), (3, 8, 3), (4, 1, 1), (4, 0, 1), (4, 2, 7),
            (4, 3, LOW + 0x14000), (4, 5, 8192), (4, 4, 0x1000), (5, 2, 3),
            (5, 4, 0x1000), (5, 0, 0xFFFFFFFF), (self.header[-1], 5, 0xFFFFFFFF),
        ])


if __name__ == "__main__":
    unittest.main()
