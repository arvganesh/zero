"""ARM32 memory attribute and ownership checks with a synthetic device tree."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import dma_trial, ram_shelf
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS, records


class Evidence(unittest.TestCase):
    def test_gic_only(self):
        init = (b"memory_region_ops_read cpu 0 mr 0x1 addr 0xc080014 value 0x0 size 4\n"
                b"memory_region_ops_write cpu 0 mr 0x1 addr 0xc000000 value 0x2 size 4\n")
        dma_trial._gic_only(init)
        for invalid in (b"", init.splitlines()[0], init.replace(b"cpu 0", b"cpu 1"),
                        init + b"unrecognized", init + init.replace(b"c080014", b"11000188"),
                        init + init.replace(b"c000000", b"1400df08")):
            with self.assertRaises(RuntimeError):
                dma_trial._gic_only(invalid)

    def test_diskless_only(self):
        for option in ("-bios", "-drive", "-blockdev", "-sd"):
            with self.assertRaises(ValueError):
                dma_trial.run(None, ["-kernel", "unused", option], None)


@unittest.skipUnless(sys.platform == "darwin", "macOS reader build required")
class Guest(unittest.TestCase):
    def test_bad_translations(self):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            tree = root / "synthetic.dtb"
            tree.write_bytes(compile_tree(DTS))
            args = amaro.build(True, dtb=tree, atlas=atlas, book=True, ram_shelf=True)
            args = ram_shelf.attach(root, args, tree, amaro.OUT / "ram-arm32.elf", records())
            expected = hashlib.sha256((root / "reader.elf").read_bytes()).hexdigest()
            result = dma_trial.run(root, args, atlas)
        self.assertEqual(result["control"], "read, sleep, wake, exit")
        self.assertEqual(result["reader_sha256"], expected)
        self.assertNotEqual(result["diagnostic_sha256"], expected)
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["rejected_non_gic_mmio"], 0)
        self.assertEqual(result["rejected"], dict(
            cached_panel=8, aliased_panel=8, cached_touch=8, aliased_touch=8,
            read_only_touch=8, exposed_telemetry=8, missing_guard=8,
            uncached_state=8, reader_maps_input=8, panel_writable_frames=8))


if __name__ == "__main__":
    unittest.main()
