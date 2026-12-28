"""Synthetic MTU3 resource checks and an optional private AO5 capture test."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qemu import ram_map, usb_map as usb


# All providers are referenced symbolically, independently of the saved
# tree's phandle numbering. No private firmware or log is needed.
SOURCE = """
/dts-v1/;
/ {
    model = "MT8113 Bellatrix device for AO5";
    compatible = "mediatek,mt8110", "mediatek,mt8512";
    #address-cells = <2>; #size-cells = <2>; interrupt-parent = <&sysirq>;
    gic: interrupt-controller@0c000000 {
        compatible = "arm,gic-v3"; interrupt-controller; #interrupt-cells = <3>;
        reg = <0 0x0c000000 0 0x40000 0 0x0c080000 0 0x200000>;
        interrupt-parent = <&gic>; interrupts = <1 9 0xf04>;
    };
    sysirq: interrupt-controller@10200a80 {
        compatible = "mediatek,mt8512-sysirq", "mediatek,mt6577-sysirq";
        reg = <0 0x10200a80 0 0x50>; interrupt-controller;
        #interrupt-cells = <3>; interrupt-parent = <&gic>;
    };
    osc: oscillator@0 {
        compatible = "fixed-clock"; #clock-cells = <0>;
        clock-frequency = <26000000>; clock-output-names = "clk26m";
    };
    top: syscon@10000000 {
        compatible = "mediatek,mt8512-topckgen", "syscon";
        reg = <0 0x10000000 0 0x1000>; #clock-cells = <1>;
    };
    infra: syscon@10001000 {
        compatible = "mediatek,mt8512-infrasys", "syscon";
        reg = <0 0x10001000 0 0x1000>; #clock-cells = <1>;
    };
    mm: syscon@14000000 {
        compatible = "mediatek,mt8512-mmsys", "syscon";
        reg = <0 0x14000000 0 0x1000>; #clock-cells = <1>;
    };
    ip: syscon@13002000 {
        compatible = "mediatek,mt8512-ipsys", "syscon";
        reg = <0 0x13002000 0 0x1000>; #clock-cells = <1>;
    };
    scp: syscon@10006000 {
        compatible = "mediatek,mt8512-scpsys", "syscon";
        reg = <0 0x10006000 0 0x1000>; #power-domain-cells = <1>;
        infracfg = <&infra>;
        clocks = <&top 96 &mm 12 &mm 13 &ip 4 &ip 5 &ip 0 &ip 6 &ip 3 &ip 8 &ip 1 &ip 9 &ip 2
                  &top 84 &top 118 &top 95 &infra 50 &top 72 &infra 27 &infra 31 &top 113>;
        clock-names = "mm", "mm-0", "mm-1", "ipsys", "ip0-0", "ip0-1", "ip0-2", "ip0-3",
                      "ip1-0", "ip1-1", "ip2-0", "ip2-1", "dsp", "dsp1", "dsp-0", "dsp-1",
                      "audafe", "audafe-0", "audsrc", "usb";
    };
    cfg: syscfg_pctl_a@10005000 {
        compatible = "mediatek,mt8512-pctl-a-syscfg", "syscon";
        reg = <0 0x10005000 0 0x1000>;
    };
    pins: pinctrl@1000b000 {
        compatible = "mediatek,mt8512-pinctrl", "mediatek,mt8113-pinctrl";
        reg = <0 0x1000b000 0 0x1000>; interrupts = <0 86 4>;
        interrupt-controller; #interrupt-cells = <2>; gpio-controller; #gpio-cells = <2>;
        mediatek,pctl-regmap = <&cfg>; pins-are-numbered;
        vbus: usbvbus_det_pins_default {
            pins_cmd_dat { pinmux = <0x1000>; input-enable; bias-disable; };
        };
    };
    iddig: extcon_iddig {
        compatible = "linux,extcon-usb-gpio"; vbus-gpios = <&pins 16 1>;
        pinctrl-names = "default"; pinctrl-0 = <&vbus>;
    };
    usb@11211000 {
        compatible = "mediatek,mtu3"; status = "okay"; dr_mode = "otg";
        reg = <0 0x11211000 0 0x2dff 0 0x11213e00 0 0x100>; reg-names = "mac", "ippc";
        #address-cells = <2>; #size-cells = <2>; ranges; interrupts = <0 16 8>;
        power-domains = <&scp 8>; clocks = <&infra 48 &top 111 &infra 0 &infra 49>;
        clock-names = "sys_ck", "ref_ck", "mcu_ck", "xhci_ck";
        extcon = <&iddig>; phys = <&selected 3>; mediatek,force-vbus; mediatek,clk-mgr;
        xhci@11210000 {
            compatible = "mediatek,mt8512-xhci"; status = "okay";
            reg = <0 0x11210000 0 0x1000>; reg-names = "mac"; interrupts = <0 52 8>;
            clocks = <&osc &osc>; clock-names = "sys_ck", "ref_ck";
        };
    };
    usb-phy@11cc0000 {
        compatible = "mediatek,generic-tphy-v2"; status = "okay";
        #address-cells = <2>; #size-cells = <2>; ranges;
        clocks = <&top 111>; clock-names = "u3phya_ref";
        selected: usb-phy@11cc0000 {
            reg = <0 0x11cc0000 0 0x400>; #phy-cells = <1>; status = "okay";
            clocks = <&osc>; clock-names = "ref"; mediatek,discth = <15>;
            mediatek,eye-term = <7>; mediatek,eye-vrt = <7>; mediatek,rev6 = <1>;
        };
        other: usb-phy@11c40000 {
            reg = <0 0x11c40000 0 0x400>; #phy-cells = <1>; status = "okay";
            clocks = <&osc>; clock-names = "ref";
        };
    };
};
"""


def tree(source=SOURCE):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=source.encode(), stderr=subprocess.PIPE, timeout=5)


class UsbMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = tree()

    def test_report(self):
        report = json.loads(json.dumps(usb.validate(self.raw)))
        self.assertFalse(report["hardware_ready"])
        self.assertFalse(report["enumeration_verified"])
        self.assertEqual((report["compatible"], report["dr_mode"]), ("mediatek,mtu3", "otg"))
        self.assertEqual((report["mac_base"], report["mac_size"]), (0x11211000, 0x2dff))
        self.assertEqual((report["ippc_base"], report["ippc_size"]), (0x11213e00, 0x100))
        self.assertEqual((report["spi"], report["intid"], report["irq_flags"]), (16, 48, 8))
        self.assertEqual(report["power_domain"], 8)
        self.assertEqual(report["oscillator_hz"], 26_000_000)
        self.assertEqual(report["phy"], dict(base=0x11cc0000, size=1024, type=3, version=2))
        self.assertEqual(report["vbus"], dict(gpio=16, active_low=True, force_vbus=True))
        self.assertEqual(report["xhci"], dict(base=0x11210000, size=4096, spi=52, intid=84, irq_flags=8))
        self.assertNotRegex(json.dumps(report), "serial|idme|phandle|/")

    def test_capture_if_available(self):
        path = ROOT.parent / "pw7-diagnostics/live/hardware.dtb"
        if not path.is_file():
            self.skipTest("Saved AO5 tree unavailable")
        self.assertEqual(usb.validate(path.read_bytes()), usb.validate(self.raw))

    def test_every_dependency_and_empty_boolean(self):
        offsets = {}
        nodes = ram_map._nodes(self.raw, offsets=offsets)
        for (path, key), pos in offsets.items():
            value = nodes[path][key]
            end = pos + ((len(value) + 3) & ~3)
            nop = struct.pack(">I", 4) * ((end - pos + 12) // 4)
            with self.subTest(path=path, missing=key), self.assertRaises(ValueError):
                usb.validate(self.raw[:pos-12] + nop + self.raw[end:])
            if value:
                bad = bytearray(self.raw)
                bad[pos + len(value) - 1] ^= 1
                with self.subTest(path=path, changed=key), self.assertRaises(ValueError):
                    usb.validate(bad)

    def test_overrides_and_conflicts(self):
        for before, after in (
                ("<&selected 3>", "<&other 3>"), ("<&selected 3>", "<&selected 4>"),
                ("<&iddig>", "<&vbus>"), ("<&pins 16 1>", "<&pins 16 0>"),
                ('"otg"', '"host"'), ("<&scp 8>", "<&scp 7>"),
                ("&infra 48", "&top 48"), ("&top 113", "&infra 113"),
                ("pins_cmd_dat {", "pins_cmd_dat { output-high;"),
                ("oscillator@0 {", 'oscillator@0 { status = "disabled";'),
                ("syscon@10006000 {", 'syscon@10006000 { status = "disabled";'),
                ("usb@11211000 {", "usb@11211000 { interrupt-parent = <&gic>;"),
                ("usb@11211000 {", "usb@11211000 { dma-coherent;"),
                ("usb@11211000 {", "usb@11211000 { usb-role-switch;"),
                ("xhci@11210000 {", "xhci@11210000 { interrupts-extended = <&sysirq 0 52 8>;"),
                ("ranges;", "ranges = <0 0 0 0 0 0x1000>;"),
                ("xhci@11210000 {", "extra@1 { reg = <0 1 0 1>; }; xhci@11210000 {")):
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                usb.validate(tree(SOURCE.replace(before, after, 1)))
        for prop in ('compatible = "mediatek,mtu3"', "interrupts = <0 52 8>",
                     "interrupts = <0 16 4>", "phys = <&selected 3>",
                     "reg = <0 0x11cc03ff 0 2>", "reg = <0 0x11c3ffff 0 2>",
                     "reg = <0 0x11213e00 0 1>", "reg = <0 0x11210000 0 1>",
                     "reg = <0 0x11211000 0 1>", "reg = <0x11211000 1>",
                     "reg = <0xffffffff 0xffffffff 0 1>"):
            source = SOURCE.replace("gic: ", "private-node { " + prop + "; }; gic: ", 1)
            with self.subTest(prop=prop), self.assertRaises(ValueError) as error:
                usb.validate(tree(source))
            self.assertNotIn("private-node", str(error.exception))

    def test_malformed_tree_and_duplicate_handles(self):
        for raw in (None, "wrong type", self.raw[:39], self.raw[:-1], self.raw + b"x",
                    bytes(usb.MAX_SIZE + 1)):
            with self.assertRaises(ValueError):
                usb.validate(raw)
        offsets = {}
        nodes = ram_map._nodes(self.raw, offsets=offsets)
        raw = bytearray(self.raw)
        start = offsets[usb.PORT, "phandle"]
        raw[start:start+4] = nodes[usb.EXTCON]["phandle"]
        with self.assertRaises(ValueError):
            usb.validate(raw)
        for offset in (8, 12, 16, 20, 32, 36):
            bad = bytearray(self.raw)
            struct.pack_into(">I", bad, offset, 0xffffffff)
            with self.assertRaises(ValueError):
                usb.validate(bad)


if __name__ == "__main__":
    unittest.main()
