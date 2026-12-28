"""Independent display address and saved-progress controls on a public tree."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from qemu import iova_trial as trial, native_image as native, ram_map, ram_shelf
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS


class Translation(unittest.TestCase):
    def test_bad_writes(self):
        def write(addr, value):
            return f"memory_region_ops_write cpu 0 mr 0x1 addr {addr:#x} value {value:#x} size 4\n".encode()
        frame = b"".join(write(*pair) for pair in (
            (trial.IMG, 0x88000000), (trial.WB, 0x90000000), (trial.RD, 0x90000000),
            (trial.START, 0x21), (trial.START, 0x20), (trial.WB, 0x9041d600),
            (trial.RD, 0x9041d600), (trial.START, 0x31), (trial.START, 0x30), (trial.SCAN, 7)))
        stopped = b"".join(frame.splitlines(keepends=True)[:5])
        trial.check_planes(frame * 2, 2, translated=True)
        trial.check_planes(stopped, 1, translated=True, failed=True)
        for bad in (stopped, frame * 2, frame.replace(b"9041d600", b"90000000"),
                    frame.replace(b"90000000", b"44d00000", 1), frame.replace(b"cpu 0", b"cpu 1"),
                    frame.replace(b"88000000", b"41000000"), frame.replace(b"size 4", b"size 1")):
            with self.assertRaises(RuntimeError):
                trial.check_planes(bad, 1, translated=True)
        with self.assertRaises(RuntimeError):
            trial.check_planes(stopped + write(trial.SCAN, 7), 1, translated=True, failed=True)

    def test_marker(self):
        raw = native.MARKER + bytes([native.RAM_EXPECTED])
        evidence = b"ROOM Library books= INKVIEW1 PASS RAM shelf records="
        marker = native.TRANSLATED
        image = raw + marker + evidence
        names, _ = native._identity(image, image, True, False, translated=True)
        self.assertIn("amaro-iova", names)
        for data, ram, mdp, translated in (
            (image, False, False, True), (image, True, True, True), (image, True, False, False),
            (raw + evidence, True, False, True), (raw + evidence + marker, True, False, True),
            (image + marker, True, False, True)
        ):
            with self.assertRaises(ValueError):
                native._identity(data, data, ram, mdp, translated=translated)

    def test_requires_diskless(self):
        cli = Path(__file__).resolve().parents[1] / "amaro.py"
        p = subprocess.run([sys.executable, cli, "reader", "--translated-dma"],
                           capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"--translated-dma requires --ram-shelf", p.stderr)

    def test_ambiguous_selector(self):
        option = ram_shelf.TRANSLATED
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input"
            path.write_bytes(b"unused")
            loaders = ram_shelf._loader(path) + ram_shelf._loader(path, ram_map.DTB)
            for selector in ([option], ["-global", option] * 2, ["-global", option + "x"]):
                args = ["emu", "-kernel", "stub", *selector, *loaders]
                with self.assertRaisesRegex(ValueError, "Ambiguous simulator DMA"):
                    ram_shelf.attach(Path(tmp), args, path, path, [(0, b"test")])
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_public_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "fixture.dtb"
            tree.write_bytes(compile_tree(DTS))
            result = trial.run(tree)
        self.assertFalse(result["hardware_ready"])
        self.assertNotEqual(result["reader_sha256"], result["translated_sha256"])
        self.assertEqual(result["matched_frames"], 10)
        self.assertEqual(result["mmc_events"], 0)
        self.assertEqual(result["mismatches"], {
            key: dict(saved_page=2, checkpoints=0, scans=0)
            for key in ("direct_on_iova", "iova_on_direct")})


if __name__ == "__main__":
    unittest.main()
