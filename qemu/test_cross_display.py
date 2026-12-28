"""Exercise the two scanout formats and reject misleading screen matches."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import cross_display as display


class Scanout(unittest.TestCase):
    def test_dma_sources_and_order(self):
        def write(addr, value):
            return f"memory_region_ops_write cpu 0 mr 0x1 addr {addr:#x} value {value:#x} size 4\n".encode()
        staging, output = 0x41000000, 0x41400000
        direct = write(0x1400df08, staging)
        via = write(0x1400df08, output)
        source = write(0x15007f00, staging)
        destination = write(0x1500af00, output)
        mdp = via + source + destination
        mapped = write(0x1400df08, 0x88000000)
        display.check_sources(mapped, 1, mdp=False, translated=True)
        with self.assertRaises(RuntimeError):
            display.check_sources(direct, 1, mdp=False, translated=True)
        with self.assertRaises(ValueError):
            display.check_sources(mapped, 1, mdp=True, translated=True)
        display.check_sources(direct * 2, 2, mdp=False)
        display.check_sources(mdp * 2, 2, mdp=True)
        for bad in (b"", direct, via, via + destination + source, mdp * 2,
                    mdp.replace(b"41000000", b"40800000"),
                    mdp.replace(b"size 4", b"size 2"), mdp.replace(b"cpu 0", b"cpu 1")):
            with self.assertRaises(RuntimeError):
                display.check_sources(bad, 1, mdp=True)
        with self.assertRaises(RuntimeError):
            display.check_sources(write(0x1400df08, 0x40800000), 1, mdp=False)

    def test_grayscale_depth(self):
        raw = bytes([0, 32, 95, 217, 255]) * (display.SIZE // 5) + bytes(display.SIZE % 5)
        shown = bytes((value // 16) * 17 for value in raw)
        self.assertNotEqual(shown[:5], raw[:5])
        self.assertEqual(display.compare_frame(raw, shown, mdp=False),
                         display.compare_frame(raw, raw, mdp=True))
        with self.assertRaises(ValueError):
            display.compare_frame(raw, shown, mdp=True)
        with self.assertRaises(ValueError):
            display.compare_frame(raw, raw, mdp=False)
        with self.assertRaises(ValueError):
            display.compare_frame(raw, b"\x01" + raw[1:], mdp=True)

    def test_blank_and_color(self):
        white = bytes([255]) * display.SIZE
        with self.assertRaises(ValueError):
            display.compare_frame(white, white, mdp=True)
        header = b"P6\n1272 1696\n255\n"
        self.assertEqual(display.luminance(header + white*3), white)
        for faulty in (header + white, header + white*3 + b"x",
                       header + b"\0" + (white*3)[1:]):
            with self.assertRaises(ValueError):
                display.luminance(faulty)


@unittest.skipUnless(os.environ.get("ZERO_BELLATRIX_QEMU"), "needs independent Bellatrix4 binary")
class Independent(unittest.TestCase):
    def test_full_interface(self):
        import amaro
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as folder:
            report = display.run(Path(folder), Path(os.environ["ZERO_BELLATRIX_QEMU"]))
            self.assertFalse(report["hardware_ready"])
            self.assertEqual(report["mmc_events"], 0)
            self.assertEqual(report["frames"]["next"], report["frames"]["wake"])
            self.assertIn("next", report["touch_steps"])
            self.assertEqual(report["bellatrix"]["mdp-writeback-failures"], 0)
            self.assertGreaterEqual(report["screens"], 10)
            self.assertEqual(report["staging_address"], 0x41000000)
            self.assertEqual(report["staged_frames_checked"], 2 * report["screens"])
            self.assertFalse(list(Path(folder).glob("*.img")))


if __name__ == "__main__":
    unittest.main()
