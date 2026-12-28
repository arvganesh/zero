"""Synthetic guest checks for the shifted Bellatrix display mappings."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import compare_bellatrix, cross_display, high_isolation, high_trial, ram_map, ram_shelf, readiness
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS, records
from qemu.test_ram_map import IOMEM

SCENARIOS = {
    'panel_no_wrot': 'tables[PANEL].mdp_l3[10] = 0',
    'panel_alias': 'tables[PANEL].mdp_l3[7] = tables[PANEL].mdp_l3[1]',
    'panel_extra': 'tables[PANEL].mdp_l3[11] = 0x1500b000 | DEVICE_PAGE | USER_RW',
    'input_mdp': 'tables[INPUT].device_l2[0x15000000 >> 21] = tables[PANEL].device_l2[0x15000000 >> 21]',
    'reader_hidden': 'tables[READER].mdp_l3[1] = tables[PANEL].mdp_l3[1]',
    'panel_cpu_output': 'tables[PANEL].ram[RAM_INDEX + 10] = 0x47400000 | DMA_RAM',
    'panel_old_output': 'tables[PANEL].ram[10] = 0x41400000 | DMA_RAM',
}


def _inputs(folder, tree, shelf):
    args = []
    for name, data, addr in (("tree", tree, ram_map.DTB), ("shelf", shelf, ram_map.SHELF_START)):
        path = folder / name
        path.write_bytes(data)
        args += ram_shelf._loader(path, addr)
    return args


@unittest.skipUnless(sys.platform == "darwin" and os.getenv("ZERO_BELLATRIX_QEMU"),
                     "requires local Bellatrix4 QEMU and the Mac font atlas")
class Bellatrix(unittest.TestCase):
    def test_shifted_mdp_without_a_private_tree(self):
        tree, books = compile_tree(DTS), records()
        shelf = ram_shelf.pack(books)
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        atlas, _ = amaro.room.fonts(amaro.OUT)
        data = amaro.compile_micro("high-ram,bellatrix-mdp", atlas=atlas, offline=True)
        ram_map.validate(tree, data, len(shelf), iomem=IOMEM, high=True, bellatrix=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            folder = Path(tmp).absolute()
            launcher, image, trace = folder / "launcher", folder / "reader.elf", folder / "trace"
            compare_bellatrix.launcher(launcher, high=True)
            image.write_bytes(data)
            args = [os.environ["ZERO_BELLATRIX_QEMU"], "-M",
                    "mt8113-bellatrix4,board=amaro,device-profile=production",
                    "-m", "1G", "-accel", "tcg", "-nodefaults", "-no-reboot", "-bios", launcher,
                    *ram_shelf._loader(image), *_inputs(folder, tree, shelf),
                    "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
            self.assertEqual(readiness.boot(args, shelf_records=len(books)), "read, sleep, wake, exit")
            self.assertEqual(readiness.trace_counts(trace)["mmc"], 0)
            # Home, page, standby, resumed page. Require each controller to
            # use the relocated input and output, in the expected order.
            expected = [(0x1400df08, 0x47400000), (0x15007f00, 0x47000000), (0x1500af00, 0x47400000)]
            writes = cross_display.register_writes(trace.read_bytes(), dict(expected))
            self.assertEqual(writes, expected * 4)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class MdpProtection(unittest.TestCase):
    def test_bad_mdp_mappings_before_mmio(self):
        tree, books = compile_tree(DTS), records()
        shelf = ram_shelf.pack(books)
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        atlas, _ = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory() as build, tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            kernel = high_isolation._inject(Path(build).absolute(), atlas, "high-ram,bellatrix-mdp",
                                            SCENARIOS)
            ram_map.validate(tree, kernel.read_bytes(), len(shelf), iomem=IOMEM,
                             high=True, bellatrix=True)
            folder = Path(tmp).absolute()
            args = [amaro.QEMU, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                    "-nodefaults", "-no-reboot", "-kernel", high_trial._stub(folder),
                    *ram_shelf._loader(kernel), *_inputs(folder, tree, shelf)]
            # Same diagnostic ELF, no injected fault. The amaro32 test board
            # has no MDP engine, so check only that the mapping probes passed
            # and that the guest refuses to claim a successful panel update.
            control = subprocess.run([
                *args, "-device", f"loader,addr={high_isolation.SELECTOR:#x},data=0,data-len=4",
                "-object", "memory-backend-ram,id=memory,size=1G",
                "-nic", "none", "-serial", "stdio", "-display", "none",
            ], input=b"q", capture_output=True, check=True, timeout=12)
            self.assertTrue(control.stdout.startswith(b"PASS EL0 translation checks\n"))
            self.assertIn(f"PASS RAM shelf records={len(books)}\n".encode(), control.stdout)
            self.assertIn(b"ERROR display unconfirmed\n", control.stdout)
            self.assertNotIn(b"ROOM ", control.stdout)
            for i, case in enumerate(SCENARIOS, 1):
                with self.subTest(case=case), tempfile.TemporaryDirectory(dir=folder) as attempt:
                    self.assertEqual(high_isolation._launch(Path(attempt), args, i, len(books)), 10)


if __name__ == "__main__":
    unittest.main()
