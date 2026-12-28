"""Exercise early rejection using the full reader and public synthetic fixtures."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import display_map as dm
from qemu import handoff_trial as trial, irq_map, native_image, ram_map, ram_shelf
from qemu.test_native_faults import DTS, records

DMA_TARGETS = {
    "hwt_port": (dm.HWT, "iommus", 19, 9),
    "hwt_larb": (dm.HWT, "mediatek,larb", 0, dm.LARB1),
    "pipeline_owner": (dm.HWT, "memory-region", 0, dm.SMI),
    "m4u_cells": (dm.M4U, "#iommu-cells", 0, 2),
    "m4u_larbs": (dm.M4U, "mediatek,larbs", 0, dm.LARB1),
    "larb_smi": (dm.LARB1, "mediatek,smi", 0, dm.LARB0),
    "rdma_provider": (dm.RDMA, "iommus", 0, dm.SMI),
    "wrot_port": (dm.WROT, "iommus", 1, 32),
}


class Evidence(unittest.TestCase):
    def test_marker(self):
        stop = "R00=00000007 R08=00000007 R12=5a455252 R13=40400000"
        trial.verify_stop(stop, 7)
        for bad in ("", stop.replace("R08", "R09"), stop.replace("4040", "4000"),
                    stop.replace("5a45", "5354"), stop.replace("07", "06")):
            with self.assertRaises(RuntimeError):
                trial.verify_stop(bad, 7)

    def test_mutations(self):
        tree = subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"], input=DTS.encode())
        edits = list(trial.cases(tree))
        self.assertEqual(len({raw for _, _, raw in edits}), 7)
        self.assertEqual(len(edits), 7)
        for name, reason, raw in edits:
            with self.subTest(name=name):
                self.assertEqual(reason, 6 if name == "bad_magic" else 7)
                self.assertEqual(len(raw), len(tree))
                with self.assertRaises(ValueError):
                    ram_map._tree(raw)

    def test_reject_storage(self):
        for option in ("-bios", "-drive", "-blockdev"):
            with self.assertRaises(ValueError):
                trial.observe(["qemu", "-kernel", "entry", option, "x"], 7)

    def check_dma(self, tree, *, captured=False):
        offsets = {}
        nodes = ram_map._nodes(tree, offsets=offsets)
        edits = list(trial.dma_cases(tree))
        self.assertCountEqual([label for label, _, _ in edits], DMA_TARGETS)
        self.assertEqual(len({raw for _, _, raw in edits}), 8)
        for label, reason, raw in edits:
            with self.subTest(label=label):
                self.assertEqual(reason, 7)
                ram_map._tree(raw)
                irq_map.validate(raw)
                path, key, index, expected = DMA_TARGETS[label]
                pos = offsets[path, key] + 4 * index
                cell = (nodes[expected]["phandle"] if isinstance(expected, str)
                        else struct.pack(">I", expected))
                # Never put tree bytes into assertion output.
                self.assertTrue(cell != tree[pos:pos + 4])
                self.assertTrue(raw == tree[:pos] + cell + tree[pos + 4:])
                with self.assertRaises(ValueError):
                    next(trial.dma_cases(raw))
                if captured:
                    with self.assertRaises(ValueError):
                        dm.validate(raw)

    def test_dma_mutations(self):
        self.check_dma(subprocess.check_output(
            ["dtc", "-q", "-I", "dts", "-O", "dtb"], input=DTS.encode()))

    @unittest.skipUnless(amaro.LIVE_DTB.is_file(), "Private saved tree unavailable")
    def test_saved_dma_mutations(self):
        tree = amaro.LIVE_DTB.read_bytes()
        dm.validate(tree)
        self.check_dma(tree, captured=True)


@unittest.skipUnless(sys.platform == "darwin", "Mac QEMU and native font atlas required")
class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        tmp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.tree = cls.root / "synthetic.dtb"
        cls.compile_tree(DTS)
        cls.args = amaro.build(True, dtb=cls.tree, atlas=atlas, book=True, ram_shelf=True)
        cls.image = amaro.OUT / "ram-arm32.elf"
        cls.info = native_image.audit_file(cls.image, ram_shelf=True)

    @classmethod
    def compile_tree(cls, text):
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", cls.tree],
                       input=text.encode(), check=True)

    def test_real_elf(self):
        self.compile_tree(DTS)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            args = ram_shelf.attach(folder, self.args, self.tree, self.image, records())
            # Make sure a valid tree and the same nonzero BSS word actually boot.
            word = self.info["segments"][-1]["start"]
            cmd = args + ["-device", f"loader,addr={word:#x},data={trial.CANARY:#x},data-len=4",
                          "-display", "none", "-serial", "stdio", "-nic", "none"]
            output = subprocess.run(cmd, input=b"q", timeout=15, capture_output=True, check=True).stdout
            self.assertIn(b"ROOM Home page=1 ", output)
            self.assertTrue(output.endswith(b"DONE micro\n"))
            report = trial.run(folder, args)
            self.assertEqual(report["reader_sha256"], self.info["sha256"])
            self.assertEqual(len(report["rejected"]), 7)
            self.assertEqual(report["cpu_rejected"], {
                "wrong_cpu": 2, "wrong_cluster": 2, "high_vectors": 3,
                "thumb_vectors": 3, "big_endian_vectors": 3, "data_cache_on": 3})
            self.assertEqual(len(report["routes_rejected"]), 9)
            self.assertEqual(set(report["routes_rejected"].values()), {7})
            self.assertEqual(report["dma_rejected"], dict.fromkeys(DMA_TARGETS, 7))
            self.assertTrue(report["writable_image_unchanged"])
            self.assertFalse(report["hardware_ready"])
            self.assertEqual(report["mmio_events"], 0)

    @unittest.skipUnless(amaro.LIVE_DTB.is_file(), "Private saved tree unavailable")
    def test_saved_dma_rejected_before_bss(self):
        for label, reason, raw in trial.dma_cases(amaro.LIVE_DTB.read_bytes()):
            with self.subTest(label=label):
                self.tree.write_bytes(raw)
                trial.observe(self.args, reason, self.info["segments"][-1])

    def test_other_card_bindings_fail(self):
        for text in ('"generic"', '"mediatek,mt8518-mmc"', '"falcon_blk", "other"'):
            with self.subTest(compatible=text):
                self.compile_tree(DTS.replace('"falcon_blk"', text))
                trial.observe(self.args, 7, self.info["segments"][-1])

    def test_ambiguous_and_disabled_routes(self):
        for marker, extra in (
                ("chosen", "linux,phandle = <89>;"),
                ("chosen", "phandle = <256>;"),
                ("cpus", "cpu@2 {};"),
                ("serial@11002000", "interrupt-parent = <4>;"),
                ("interrupt-controller@10200a80", 'status = "disabled";'),
                ("psci", 'status = "disabled";'),
                ("timer", "interrupts-extended = <4 1 11 0xf08>;"),
                ("pinctrl@1000b000", "interrupt-map;")):
            with self.subTest(marker=marker, extra=extra):
                # Place a child after all parent properties.
                if marker == "cpus":
                    text = DTS.replace("cpu@0 {", extra + " cpu@0 {", 1)
                else:
                    text = DTS.replace(marker + " {", marker + " { " + extra, 1)
                self.compile_tree(text)
                with self.assertRaises(ValueError):
                    irq_map.validate(self.tree.read_bytes())
                trial.observe(self.args, 7, self.info["segments"][-1])

    def test_bad_route_rejected_before_snapshot(self):
        self.compile_tree(DTS.replace('method = "smc"', 'method = "hvc"'))
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            with self.assertRaises(ValueError):
                ram_shelf.attach(folder, self.args, self.tree, self.image, records())
            self.assertEqual(list(folder.iterdir()), [])

    def test_parser_rejects_ambiguity(self):
        # dtc itself rejects duplicates, so introduce them after compilation.
        self.compile_tree(DTS.replace("chosen {", "left {}; rght {}; chosen {")
                          .replace("timer {", "timer { alpha; bravo;"))
        tree = self.tree.read_bytes()
        for source, replacement in [(b"rght", b"left"), (b"bravo", b"alpha"),
                                    (b"rght", b"r/ht"), (b"alpha", b"alph/")]:
            with self.subTest(source=source, replacement=replacement):
                self.assertEqual(tree.count(source), 1)
                self.tree.write_bytes(tree.replace(source, replacement))
                trial.observe(self.args, 7, self.info["segments"][-1])

    def test_table_boundary(self):
        # Ten fixed regions and the initrd leave 117 slots. Each extra
        # page is disjoint from the startup stack and the complete shelf.
        def reserved(count):
            extra = "".join(f"/memreserve/ {0x45600000 + i * 4096:#x} 4096;\n" for i in range(count))
            self.compile_tree(DTS.replace("/dts-v1/;", "/dts-v1/;\n" + extra))
        reserved(117)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            cmd = ram_shelf.attach(Path(tmp), self.args, self.tree, self.image, records())
            run = subprocess.run(cmd + ["-display", "none", "-serial", "stdio", "-nic", "none"],
                                 input=b"q", capture_output=True, timeout=15, check=True)
            self.assertIn(b"ROOM Home page=1 ", run.stdout)
        reserved(118)
        with self.assertRaises(ValueError):
            ram_map._tree(self.tree.read_bytes())
        trial.observe(self.args, 7, self.info["segments"][-1])

    def test_extra_regions(self):
        # Adjacent disjoint extents are legal. Overlapping or dynamic entries,
        # disabled resources, empty nodes and hidden second memory banks are not.
        for extra in ("empty {};", "dynamic { size = <0 4096>; };",
                      "bad { reg = <0 0x45600000 0 4096>; reusable; };",
                      "bad { reg = <0 0x45600000 0 4096>; status = \"disabled\"; };",
                      "a { reg = <0 0x45600000 0 8192>; }; b { reg = <0 0x45601000 0 4096>; };",
                      "a { reg = <0 0x45600000 0 4096>; child {}; };"):
            with self.subTest(extra=extra):
                self.compile_tree(DTS.replace("ranges;", "ranges; " + extra, 1))
                trial.observe(self.args, 7, self.info["segments"][-1])
        for extra in ("memory@50000000 {};", "chosen@1 {};", "reserved-memory@0 {};"):
            with self.subTest(extra=extra):
                self.compile_tree(DTS.replace("chosen {", extra + " chosen {", 1))
                trial.observe(self.args, 7, self.info["segments"][-1])


if __name__ == "__main__":
    unittest.main()
