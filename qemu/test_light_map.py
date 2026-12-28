"""Synthetic AO5 front light tree and log, with an optional private cross-check."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qemu import light_map


SOURCE = """
/dts-v1/;
/ {
    model = "MT8113 Bellatrix device for AO5";
    compatible = "mediatek,mt8110", "mediatek,mt8512";
    #address-cells = <2>; #size-cells = <2>; interrupt-parent = <&sysirq>;
    aliases { i2c0 = "/i2c@11007000"; };
    gic: interrupt-controller@0c000000 {
        compatible = "arm,gic-v3"; interrupt-controller; #interrupt-cells = <3>;
        reg = <0 0xc000000 0 0x40000 0 0xc080000 0 0x200000>; interrupt-parent = <&gic>;
    };
    sysirq: interrupt-controller@10200a80 {
        compatible = "mediatek,mt8512-sysirq", "mediatek,mt6577-sysirq";
        reg = <0 0x10200a80 0 0x50>; interrupt-controller;
        #interrupt-cells = <3>; interrupt-parent = <&gic>;
    };
    top: syscon@10000000 {
        compatible = "mediatek,mt8512-topckgen", "syscon";
        reg = <0 0x10000000 0 0x1000>; #clock-cells = <1>;
    };
    infra: syscon@10001000 {
        compatible = "mediatek,mt8512-infrasys", "syscon";
        reg = <0 0x10001000 0 0x1000>; #clock-cells = <1>;
    };
    cfg: syscfg_pctl_a@10005000 {
        compatible = "mediatek,mt8512-pctl-a-syscfg", "syscon";
        reg = <0 0x10005000 0 0x1000>;
    };
    pins: pinctrl@1000b000 {
        compatible = "mediatek,mt8512-pinctrl", "mediatek,mt8113-pinctrl";
        reg = <0 0x1000b000 0 0x1000>; pins-are-numbered; mediatek,pctl-regmap = <&cfg>;
        interrupt-controller; #interrupt-cells = <2>; interrupts = <0 86 4>;
        gpio-controller; #gpio-cells = <2>;
        wire: i2c0 { pins_bus { pinmux = <0x4001 0x4101>; input-enable; bias-disable; }; };
        active: fp9967pinsdefault {
            pins_cmd_dat { pinmux = <0>; bias-disable; };
            pins_bl_adj { pinmux = <0x2c00 0x2d00>; output-low; bias-disable; };
            pins_fault_int { pinmux = <0x1d00>; input-enable; bias-disable; };
        };
        asleep: fp9967pinssleep {
            pins_cmd_dat { pinmux = <0>; input-enable; bias-pull-down = <101>; };
            pins_bl_adj { pinmux = <0x2c00 0x2d00>; input-enable; bias-pull-down = <101>; };
            pins_fault_int { pinmux = <0x1d00>; input-enable; bias-disable; };
        };
    };
    i2c@11007000 {
        compatible = "mediatek,mt8512-i2c"; reg = <0 0x11007000 0 256 0 0x11000080 0 128>;
        interrupts = <0 23 8>; clock-div = <1>; clocks = <&infra 41 &infra 25>;
        clock-names = "main", "dma"; assigned-clocks = <&top 82>;
        assigned-clock-parents = <&top 46>; clock-frequency = <400000>;
        #address-cells = <1>; #size-cells = <0>; status = "okay";
        pinctrl-names = "default", "sleep"; pinctrl-0 = <&wire>; pinctrl-1 = <&wire>;
        opt3001@44 { compatible = "ti,opt3001"; reg = <0x44>; status = "disabled"; };
        fp9967@26 {
            compatible = "fp9967"; reg = <0x26>; enable-gpios = <&pins 0 0>;
            fault-gpios = <&pins 29 1>; interrupt-parent = <&pins>; interrupts = <29 2>;
            pinctrl-names = "default", "sleep"; pinctrl-0 = <&active>; pinctrl-1 = <&asleep>;
            bl@0 { label = "fp9967-bl0"; enable = <1>; mapmode = <1>; color = <1>; };
            bl@1 { label = "fp9967-bl1"; enable = <1>; mapmode = <1>; color = <0>; };
        };
    };
};
"""

LOG = b"""[    1.000000] frontlight dev entries driver.
[    1.000001] fp996x 0-0026: fp9967 model found
[    1.000002] fp996x 0-0026: irq = 63
[    1.000003] fp996x 0-0026: GPIO lookup for consumer fault
[    1.000004] fp996x 0-0026: using device tree for GPIO lookup
[    1.000005] of_get_named_gpiod_flags: parsed 'fault-gpios' property of node '/i2c@11007000/fp9967@26[0]' - status (0)
[    1.000006] fp996x 0-0026: GPIO lookup for consumer enable
[    1.000007] fp996x 0-0026: using device tree for GPIO lookup
[    1.000008] of_get_named_gpiod_flags: parsed 'enable-gpios' property of node '/i2c@11007000/fp9967@26[0]' - status (0)
[    1.000009] new frontlight device (backlight:fp9967-bl0) registered.
[    1.000010] new frontlight device (backlight:fp9967-bl1) registered.
"""


def tree(text=SOURCE):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=text.encode(), timeout=5)


class LightMap(unittest.TestCase):
    def test_profiles(self):
        result = light_map.validate(tree(), LOG)
        self.assertEqual((result["bus"], result["address"], result["clock_hz"]), (0, 38, 400000))
        self.assertEqual([c["archived_role"] for c in result["channels"]], ["amber", "white"])
        self.assertTrue(all(c["registered"] for c in result["channels"]))
        self.assertEqual(result["sleep_input_pull_down"], [0, 44, 45])
        self.assertEqual((result["intid"], result["linux_fault_irq"], result["fault_gpio"]), (55, 63, 29))
        self.assertFalse(result["ambient_sensor"]["enabled"])
        for field in ("hardware_ready", "suspend_verified", "calibration_verified", "physical_output_verified"):
            self.assertFalse(result[field])
        alternate = SOURCE.replace("aliases {", 'secret { phandle = <1>; id = "PRIVATE"; }; aliases {')
        clean = light_map.validate(tree(alternate), b"[  0.000000] PRIVATE\n" + LOG)
        self.assertNotIn("PRIVATE", json.dumps(clean))
        self.assertEqual(result, clean)

    def test_capture_if_present(self):
        evidence = ROOT.parent / "pw7-diagnostics"
        path, log = evidence / "live/hardware.dtb", evidence / "dmesg.txt"
        if not path.is_file() or not log.is_file():
            self.skipTest("Private AO5 tree and boot log are optional")
        self.assertEqual(light_map.validate(path.read_bytes(), log.read_bytes()),
                         light_map.validate(tree(), LOG))

    def test_reject_route_changes(self):
        for old, new in (
            ("AO5", "AO6"), ("i2c0 =", "i2c1 ="), ("400000>", "1000000>"),
            ("0 23 8", "0 23 4"), ("0 86 4", "0 87 4"), ("&infra 41", "&top 41"),
            ("&top 46", "&top 44"), ("<0x26>", "<0x27>"), ("mt8512-i2c", "PRIVATE"),
            ("&pins 0 0", "&pins 0 1"), ("&pins 29 1", "&pins 29 0"), ("29 2", "29 1"),
            ("0x4101", "0x4102"), ("&asleep", "&active"), ("&active", "&wire"),
            ("output-low;", "output-high;"), ("input-enable; bias-pull-down", "bias-pull-down"),
            ("<101>", "<102>"), ("fp9967-bl0", "fp9967-bl1"), ("enable = <1>", "enable = <0>"),
            ("color = <0>", "color = <1>"), ("mapmode = <1>", "mapmode = <0>"),
            ("bl@0 {", "single_channel; bl@0 {"), ("bl@0 {", "bl@2 {}; bl@0 {"),
            ("disabled", "okay"), ("fp9967@26 {", "other@27 { reg = <0x26>; }; fp9967@26 {"),
            ("aliases {", "dup@110000ff { reg = <0 0x110000ff 0 1>; }; aliases {"),
            ("aliases {", "dup@11007000 { reg = <0 0x11007000 0 1>; }; aliases {"),
            ("aliases {", 'aliases { i2c5 = "/i2c@11007000";'),
            ("aliases {", "dup { interrupts = <0 23 8>; }; aliases {"),
            ("aliases {", "dup { interrupt-parent = <&pins>; interrupts = <29 2>; }; aliases {"),
            ("&pins>; interrupts", "&sysirq>; interrupts"),
        ):
            with self.subTest(change=old):
                self.assertIn(old, SOURCE)
                with self.assertRaises(ValueError) as caught:
                    light_map.validate(tree(SOURCE.replace(old, new, 1)), LOG)
                self.assertNotIn("PRIVATE", str(caught.exception))
        ch = [line for line in SOURCE.splitlines() if "bl@" in line]
        reversed_order = SOURCE.replace("\n".join(ch), "\n".join(reversed(ch)))
        with self.assertRaises(ValueError):
            light_map.validate(tree(reversed_order), LOG)

    def test_reject_log_changes(self):
        dtb = tree()
        for altered in (LOG + LOG, LOG[:-20], LOG.replace(b"0026", b"0025"),
                        LOG.replace(b"irq = 63", b"irq = 55"), LOG.replace(b"bl1", b"bl0"),
                        LOG.replace(b"status (0)", b"status (-1)"), LOG.replace(b"1.000010", b"1.000008"),
                        b"PRIVATE fp996x\n" + LOG, b"\xff" + LOG, LOG + b"\0", bytes(4 << 20) + LOG):
            with self.assertRaises(ValueError) as caught:
                light_map.validate(dtb, altered)
            self.assertNotIn("PRIVATE", str(caught.exception))

    def test_bad_trees(self):
        data = tree()
        for bad in (data[:-1], data[:39], b"\0" * 100, bytes(0x80001), None):
            with self.assertRaises(ValueError):
                light_map.validate(bad, LOG)


if __name__ == "__main__":
    unittest.main()
