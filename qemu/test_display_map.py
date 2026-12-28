"""Exercise the AO5 display graph using in-memory edits of the saved tree."""
import json
from pathlib import Path
import struct
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import display_map as dm

CAPTURE = BASE.parent / "pw7-diagnostics/live/hardware.dtb"


def edit(data, node, prop, change):
    """Replace a same-sized property or NOP its token without repacking the capture."""
    names, = struct.unpack_from(">I", data, 12)
    pos = 0
    for name in node.strip("/").split("/"):
        marker = struct.pack(">I", 1) + name.encode("ascii") + b"\0"
        pos = (data.index(marker, pos) + len(marker) + 3) & ~3
    while True:
        tag, size, name = struct.unpack_from(">III", data, pos)
        if tag == 4:
            pos += 4
            continue
        if tag != 3:
            raise AssertionError(f"Missing test property {node} {prop}")
        start = pos + 12
        end = (start + size + 3) & ~3
        if data.startswith(prop.encode("ascii") + b"\0", names + name):
            if data[start:start + size] != dm.ram_map._nodes(data)[node][prop]:
                raise AssertionError("Wrong test node")
            if change is None:
                return data[:pos] + struct.pack(">I", 4) * ((end - pos) // 4) + data[end:]
            value = change(data[start:start + size])
            if len(value) != size:
                raise AssertionError("Test edit would change DTB length")
            return data[:start] + value + data[start + size:]
        pos = end


class InputBounds(unittest.TestCase):
    def test_malformed_tree(self):
        for bad in (None, b"", bytes(40), bytes(0x80001)):
            with self.assertRaises(ValueError):
                dm.validate(bad)

    def test_unresolved_or_ambiguous_handle(self):
        with self.assertRaises(ValueError):
            dm._Route({}).refs(dm.M4U)
        for invalid in (b"", bytes(4), b"\xff" * 4, dm._cells(1)):
            with self.assertRaises(ValueError):
                dm._Route({"a": {"phandle": dm._cells(1)}, "b": {"phandle": invalid}})


@unittest.skipUnless(CAPTURE.is_file(), "Requires the private local AO5 device-tree capture")
class DisplayGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = CAPTURE.read_bytes()

    def test_public_report(self):
        info = dm.validate(self.data)
        self.assertFalse(info["hardware_ready"])
        self.assertEqual(info["panel"], dict(width=1272, height=1696, monochrome=True, dual_mode=True))
        self.assertEqual(info["pipeline"], dict(start=0x44600000, end=0x45600000,
                                               work_start=0x44d00000, work_end=0x4553ac00))
        self.assertEqual(info["windows"], [{"base": b, "size": 65536} for b in (0x14000000, 0x15000000)])
        self.assertEqual(info["dma"]["hwtcon_ports"], [0, 1, 2, 3, 4, 5, 6, 8, 9, 7])
        self.assertEqual(info["dma"]["mdp_ports"], [32, 33])
        self.assertEqual(info["mailbox"]["hwtcon_channels"], [0, 1, 2])
        self.assertEqual(len(info["clocks"]["names"]), 12)
        self.assertEqual(info["interrupts"]["lut_release"], dict(spi=183, intid=215, flags=8))
        self.assertNotRegex(json.dumps(info), r"/|serial|idme|phandle")

    def test_handles_resolve_by_node_not_number(self):
        fresh = dm._cells(0x11122233)
        rerouted = edit(self.data, dm.PIPE, "phandle", lambda _: fresh)
        with self.assertRaises(ValueError):
            dm.validate(rerouted)
        same = edit(rerouted, dm.HWT, "memory-region", lambda _: fresh)
        self.assertEqual(dm.validate(same), dm.validate(self.data))

    def test_missing_edges_and_providers(self):
        for node, fields in (
                (dm.HWT, "clocks mboxes iommus mediatek,larb interrupts memory-region "
                         "vcore-supply hwtcon-dvfsrc-vcore-supply hwtcon-opp interconnects pinctrl-1"),
                (dm.PIPE, "no-map"), (dm.LARB0, "mediatek,smi"), (dm.GCE, "#mbox-cells"),
                (dm.M4U, "mediatek,larbs"), (dm.GIC, "interrupt-controller"),
                (dm.RDMA, "mediatek,gce"), (dm.WROT, "iommus"), (dm.BUCK, "regulator-name"),
                (dm.PANEL, "display_width dual_mode")):
            for prop in fields.split():
                with self.subTest(node=node, prop=prop), self.assertRaises(ValueError):
                    dm.validate(edit(self.data, node, prop, None))

    def test_corrupt_resources(self):
        for node, fields in (
                (dm.HWT, "reg interrupts specified_mmsysclk clocks clock-names mboxes iommus "
                         "interconnects vcore-supply pinctrl-0 operating-points-v2"),
                (dm.PANEL, "panel_width panel_height display_height panel_dpi_clk dual_mode cfa_panel"),
                (dm.PIPE, "reg compatible"), (dm.M4U, "interrupts #iommu-cells reg clocks"),
                (dm.GCE, "reg interrupts clocks"), (dm.MMSYS, "reg #clock-cells"),
                (dm.SMI, "power-domains clocks"), (dm.SCP, "#power-domain-cells smi_comm"),
                (dm.LARB1, "reg mediatek,smi"), (dm.GIC, "reg"), (dm.SYSIRQ, "interrupt-parent"),
                (dm.OPP + "/opp-2", "opp-hz"), (dm.BUCK, "regulator-max-microvolt"),
                (dm.PMIC, "reg"), (dm.DVFS, "#interconnect-cells"), (dm.VCORE, "regulator-name"),
                (dm.WROT, "interrupts clocks"), ("/mdp_larb1", "dma-ranges dma_mask_bit")):
            for prop in fields.split():
                with self.subTest(node=node, prop=prop), self.assertRaises(ValueError):
                    dm.validate(edit(self.data, node, prop, lambda b: b[:-1] + bytes([b[-1] ^ 1])))

    def test_wrong_but_existing_provider_and_unexpected_aliases(self):
        nodes = dm.ram_map._nodes(self.data)
        for node, prop, value in (
                (dm.HWT, "mediatek,larb", nodes[dm.LARB1]["phandle"]),
                (dm.HWT, "vcore-supply", nodes[dm.VCORE]["phandle"]),
                (dm.HWT, "pinctrl-1", nodes[dm.HWT]["pinctrl-0"]),
                (dm.GCE, "phandle", nodes[dm.M4U]["phandle"]),
                (dm.M4U, "mediatek,larbs", nodes[dm.LARB1]["phandle"] + nodes[dm.LARB0]["phandle"]),
                ("/serial@11002000", "reg", struct.pack(">QQ", 0x1400ffff, 2)),
                ("/serial@11002000", "interrupts", dm._cells(0, 172, 8))):
            with self.subTest(node=node, prop=prop), self.assertRaises(ValueError):
                dm.validate(edit(self.data, node, prop, lambda _: value))
        with self.assertRaises(ValueError):
            dm.validate(self.data[:-4])


if __name__ == "__main__":
    unittest.main()
