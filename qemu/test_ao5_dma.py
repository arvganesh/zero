"""Run the real ARM32 handoff validator on synthetic display DMA routes."""
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import amaro
from qemu import display_map as dm, entry_audit as audit
from qemu.test_display_map import edit
from qemu.test_native_faults import DTS


def compile_tree(source):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=source.encode(), stderr=subprocess.PIPE, timeout=5)


MDP, ENGINE = "/mdp_larb1", "/rdma0@15007000"
REQUIRED = {
    dm.HWT: "iommus mediatek,larb memory-region",
    dm.PIPE: "phandle compatible no-map reg",
    dm.M4U: "phandle compatible reg interrupts #iommu-cells mediatek,larbs",
    dm.SMI: "phandle compatible reg",
    dm.LARB0: "phandle compatible reg mediatek,smi",
    dm.LARB1: "phandle compatible reg mediatek,smi",
    MDP: "compatible mediatek,larb-id dma_mask_bit dma-ranges iommus",
    dm.RDMA: "compatible reg interrupts mediatek,larb iommus",
    dm.WROT: "phandle compatible reg interrupts mediatek,larb iommus",
    ENGINE: "phandle compatible interrupts mediatek,mdp_larb iommus mdp_rdma mdp_wrot0",
}


class DisplayDma(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(work.cleanup)
        cls.root = Path(work.name)
        cls.tree = compile_tree(DTS)
        cls.stub = audit.make_stub(cls.root)
        cls.image = cls.root / "probe.elf"
        audit.compile_arm(HERE / "entry_probe.rs", cls.image, HERE / "entry_probe.ld",
                          "armv7a-none-eabi")
        audit.audit_probe(cls.image.read_bytes())

    def trial(self, raw, expected=7):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            path = Path(tmp) / "fixture.dtb"
            path.write_bytes(raw)
            result = audit.trial(Path(tmp), amaro.QEMU, self.stub, self.image, path, expected)
            self.assertEqual(result["stack_pointer"], audit.TOP)
            self.assertEqual((result["mmio_reads"], result["mmio_writes"]), (0, 0))

    def test_captured_order_and_consistent_handle_renumbering(self):
        self.trial(self.tree, 0)
        original = dm.ram_map._nodes(self.tree)
        self.assertEqual(struct.unpack(">20I", original[dm.HWT]["iommus"])[1::2], dm.PORTS)
        # Existing guest-wide phandle storage is bounded to 1..255.
        for old, new in (("0x3d", "0xd1"), ("0x3e", "0xd2"), ("0x2d", "0xd3")):
            with self.subTest(handle=old):
                # The M4U ID is also a prefix of an unrelated memory size.
                self.trial(compile_tree(re.sub(rf"\b{old}\b", new, DTS)), 0)

    @unittest.skipUnless(amaro.LIVE_DTB.is_file(), "Private captured AO5 DTB unavailable")
    def test_saved_route_matches_synthetic(self):
        raw = amaro.LIVE_DTB.read_bytes()
        seen = dm.ram_map._nodes(raw)
        fixture = dm.ram_map._nodes(self.tree)
        for path, names in REQUIRED.items():
            for prop in names.split():
                with self.subTest(path=path, prop=prop):
                    self.assertTrue(fixture[path][prop] == seen[path][prop])
        self.trial(raw, 0)

    def test_all_required_edges_and_enabled_providers(self):
        for path, names in REQUIRED.items():
            marker = path.rsplit("/", 1)[1] + " {"
            self.assertEqual(DTS.count(marker), 1)
            with self.subTest(path=path, disabled=True):
                self.trial(compile_tree(DTS.replace(marker, marker + ' status = "disabled";')))
            for prop in names.split():
                with self.subTest(path=path, missing=prop):
                    self.trial(edit(self.tree, path, prop, None))

    def test_redirected_routes(self):
        for path, prop, value in (
                (dm.HWT, "memory-region", [0x2c]), (dm.HWT, "mediatek,larb", [0x2d]),
                (dm.M4U, "#iommu-cells", [2]), (dm.M4U, "interrupts", [0, 75, 4]),
                (dm.M4U, "mediatek,larbs", [0x2d, 0x2c]), (dm.LARB0, "mediatek,smi", [4]),
                (dm.LARB1, "reg", [0, 0x15002000, 0, 0x2000]), (dm.SMI, "phandle", [4]),
                (dm.RDMA, "iommus", [0x3d, 33]), (dm.WROT, "mediatek,larb", [0x2c]),
                (ENGINE, "mdp_rdma", [0x49]), (ENGINE, "mdp_wrot0", [0x46]),
                (MDP, "dma-ranges", [2, 0, 0, 0x41000000, 1, 0]), (MDP, "dma_mask_bit", [32])):
            with self.subTest(path=path, prop=prop):
                self.trial(edit(self.tree, path, prop, lambda _: dm._cells(*value)))
        for offset in range(20):
            def change(data):
                words = list(struct.unpack(">20I", data))
                words[offset] = 0x2d if offset % 2 == 0 else words[offset] ^ 1
                return dm._cells(*words)
            with self.subTest(iommus_cell=offset):
                self.trial(edit(self.tree, dm.HWT, "iommus", change))

    def test_overrides_ambiguous_owners_and_malformed_cells(self):
        # Introduce duplicates after dtc, which would reject them itself.
        duplicate = compile_tree(DTS.replace("chosen {", "chosen { phandle = <201>;"))
        self.trial(edit(duplicate, "/chosen", "phandle", lambda _: dm._cells(0x3d)))
        duplicate = compile_tree(DTS.replace("hwtcon_v2@14000000 {",
                                             "hwtcon_v2@14000000 { iommuz = <0x3d 1>;"))
        self.assertEqual(duplicate.count(b"iommuz\0"), 1)
        self.trial(duplicate.replace(b"iommuz\0", b"iommus\0"))
        for marker, extra in (
                ("/ {", "dma-ranges;"),
                ("iommu@10209000 {", "interrupt-parent = <4>;"),
                ("larb@14003000 {", "dma-noncoherent;"),
                ("wrot@1500a000 {", "dma-coherent;"),
                ("hwtcon_v2@14000000 {", "iommu-map = <0 0x3d 0 10>;"),
                ("chosen {", "memory-region = <0x3e>;"),
                ("chosen {", "iommus = <0x3d 3>;"),
                ("chosen {", "reg = <0 0x10208fff 0 2>;"),
                ("chosen {", "reg = <0 0x15007000 0 0x1000>;"),
                ("chosen {", 'compatible = "mediatek,mt8512-m4u";'),
                ("chosen {", 'compatible = "other", "mediatek,hwtcon_v2";')):
            with self.subTest(node=marker, extra=extra):
                self.assertEqual(DTS.count(marker), 1)
                self.trial(compile_tree(DTS.replace(marker, marker + " " + extra)))
        for before, after in (("0x3d 9 0x3d 7>", "0x3d 9 0x3d>"),
                              ("0x2c 0x2d>", "0x2c 0x2d 0x2d>"),
                              ("memory-region = <0x3e>", "memory-region = <0x3e 0x3e>")):
            with self.subTest(before=before):
                self.assertEqual(DTS.count(before), 1)
                self.trial(compile_tree(DTS.replace(before, after)))


if __name__ == "__main__":
    unittest.main()
