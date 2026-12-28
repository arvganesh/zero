"""Test touch faults on the diskless reader with public DTB and book fixtures."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import ram_shelf, touch_trial as trial
from qemu.test_native_faults import DTS, records


class Evidence(unittest.TestCase):
    def test_storage_refused(self):
        for flag in ("-drive", "-bios", "-sd", "-blockdev"):
            with self.assertRaises(ValueError):
                trial.exercise(["-kernel", "x", flag], None, "control")

    def test_trace(self):
        writes = [(0x1000b0c0, 0x8000), (0x1100019c, 0x41a01000), (0x110001a0, 0x41a01040),
                  (0x110001a4, 1), (0x110001a8, 1), (0x11000188, 1),
                  (0x1001e024, 1), (0x1001e008, 0), (0x11000188, 0), (0x1000b0c0, 0x8000)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace"

            def check(rows, count=1):
                path.write_text("".join(f"memory_region_ops_write cpu 0 mr 0x12 addr {a:#x} value {v:#x} size 4\n"
                                        for a, v in rows))
                trial.check_trace(path, count)
            check(writes)
            for rows in ([], writes[:-2], writes + [(0x11230000, 0)], writes[1:], writes * 2,
                         writes + [(0x1000b100, 0x8000)], writes + [(0x11000188, 1)], writes + [(0x1001e008, 15)]):
                with self.assertRaises(RuntimeError):
                    check(rows)


@unittest.skipUnless(sys.platform == "darwin", "Mac QEMU and native font atlas required")
class Trial(unittest.TestCase):
    def test_faults(self):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            dtb = root / "synthetic.dtb"
            subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb],
                           input=DTS.encode(), check=True)
            args = amaro.build(True, dtb=dtb, atlas=atlas, book=True, ram_shelf=True)
            pages = records()
            # Two pages in the default layout, no host checkpoint stream.
            pages.insert(5, (0, struct.pack("<4H", 1, 2, 1, 0) + b"Second page.\0\0"))
            index, header = bytearray(pages[0][1][:128]), bytearray(pages[1][1])
            struct.pack_into("<H", index, 12, len(pages))
            struct.pack_into("<H", header, 14, 2)
            pages[:2] = [(0, bytes(index)), (0, bytes(header))]
            args = ram_shelf.attach(root, args, dtb, amaro.OUT / "ram-arm32.elf", pages)
            result = trial.run(root, args)
            self.assertFalse(result["hardware_ready"])
            self.assertEqual(result["mmc_events"], 0)
            cases = result["cases"]
            self.assertEqual(len(cases), 9)
            self.assertEqual(cases["control"]["navigation"], "touch")
            self.assertEqual(cases["release_bad_slot"]["transfers"], 6)
            for key in ("wrong_chip", "probe_nack", "probe_timeout", "release_timeout",
                        "release_nack", "release_short", "standby_nack"):
                self.assertEqual(cases[key]["navigation"], "uart")
                self.assertEqual(cases[key]["restored_page"], 1)


if __name__ == "__main__":
    unittest.main()
