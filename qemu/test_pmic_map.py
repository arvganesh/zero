"""Read-only AO5 PMIC map checks using synthetic FDTs and an optional capture."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import pmic_map


SOURCE = """
/dts-v1/;
/ {
    model = "MT8113 Bellatrix device for AO5";
    #address-cells = <2>; #size-cells = <2>; interrupt-parent = <1>;
    aliases { i2c1 = "/i2c@10019000"; };
    interrupt-controller@0c000000 {
        compatible = "arm,gic-v3"; interrupt-controller; #interrupt-cells = <3>;
        reg = <0 0x0c000000 0 0x40000 0 0x0c080000 0 0x200000>;
        phandle = <4>; interrupt-parent = <4>;
    };
    interrupt-controller@10200a80 {
        compatible = "mediatek,mt8512-sysirq", "mediatek,mt6577-sysirq";
        interrupt-controller; #interrupt-cells = <3>; interrupt-parent = <4>;
        reg = <0 0x10200a80 0 0x50>; phandle = <1>;
    };
    pinctrl@1000b000 {
        compatible = "mediatek,mt8512-pinctrl", "mediatek,mt8113-pinctrl";
        reg = <0 0x1000b000 0 0x1000>; interrupt-controller; #interrupt-cells = <2>;
        interrupts = <0 86 4>; phandle = <22>;
    };
    syscon@10001000 {
        compatible = "mediatek,mt8512-infrasys", "syscon";
        reg = <0 0x10001000 0 0x1000>; #clock-cells = <1>; phandle = <3>;
    };
    i2c@10019000 {
        compatible = "mediatek,mt8512-i2c"; status = "okay";
        #address-cells = <1>; #size-cells = <0>;
        reg = <0 0x10019000 0 0x100 0 0x11000100 0 0x80>;
        interrupts = <0 127 8>; clock-frequency = <1000000>;
        clock-names = "main", "dma"; clocks = <3 42 3 25>;
        bd71828@4b {
            compatible = "rohm,bd71828"; reg = <0x4b>; status = "okay";
            interrupt-parent = <22>; interrupts = <62 8>; wakeup-source;
            interrupt-controller; #interrupt-cells = <2>; system-power-controller;
        };
        bd71828@4d {
            compatible = "rohm,bd71828_h"; reg = <0x4d>; status = "okay";
        };
    };
};
"""


def tree(source=SOURCE):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=source.encode(), timeout=5)


class PmicMap(unittest.TestCase):
    def test_expected_route(self):
        result = json.loads(json.dumps(pmic_map.validate(tree())))
        self.assertEqual((result["bus"], result["address"], result["compatible"]),
                         (1, 0x4b, "rohm,bd71828"))
        self.assertEqual((result["i2c_base"], result["i2c_size"]), (0x10019000, 256))
        self.assertEqual((result["dma_base"], result["dma_size"]), (0x11000100, 128))
        self.assertEqual((result["spi"], result["intid"], result["irq_flags"]), (127, 159, 8))
        self.assertEqual((result["irq_pin"], result["irq_pin_flags"]), (62, 8))
        self.assertEqual(result["clock_hz"], 1000000)
        self.assertFalse(result["hardware_ready"])

    def test_current_requires_a_single_supported_primary_sense_value(self):
        key = "rohm,charger-sense-resistor"
        marker = "system-power-controller;"

        def sense(value, node=marker):
            return tree(SOURCE.replace(node, f"{node} {key} = <{value}>;"))

        self.assertNotIn("sense_nohm", pmic_map.validate(tree()))
        valid = pmic_map.validate(sense(30000000), current=True)
        self.assertEqual(valid["sense_nohm"], 30000000)
        self.assertFalse(valid["hardware_ready"])
        for bad in (tree(), sense(0), sense(30), sense(10000000), sense("0 30000000"),
                    sense(30000000, "reg = <0x4d>;")):
            with self.assertRaisesRegex(ValueError, key):
                pmic_map.validate(bad, current=True)

    def test_admission_cases(self):
        from qemu import pmic_admission
        original = tree()
        changes = dict(pmic_admission.cases(original))
        self.assertEqual(len(changes), 12)
        self.assertEqual(len(set(changes.values())), 12)
        for label, altered in changes.items():
            with self.subTest(label=label):
                self.assertEqual(len(altered), len(original))
                with self.assertRaises(ValueError):
                    pmic_map.validate(altered)

    def test_saved_tree_if_present(self):
        path = BASE.parent / "pw7-diagnostics/live/hardware.dtb"
        if not path.is_file():
            self.skipTest("Private AO5 capture unavailable")
        self.assertEqual(pmic_map.validate(path.read_bytes()), pmic_map.validate(tree()))

    def test_inconsistent_routes(self):
        for before, after in [
            ("AO5", "AO4"), ("i2c1 =", "i2c0 ="), ("mt8512-i2c", "other"),
            ("0x10019000", "0x1001e000"), ("0x11000100", "0x11000180"),
            ("0x11000100 0 0x80", "0x11000100 0 0x100"),
            ("0 127 8", "0 117 8"), ("0 127 8", "0 127 4"), ("62 8", "15 8"),
            ("0 86 4", "0 86 8"), ("1000000>", "400000>"), ("3 42 3 25", "3 42 3 26"),
            ('"main", "dma"', '"dma", "main"'), ("rohm,bd71828_h", "rohm,bd71828"),
            ('"rohm,bd71828"', '"rohm,bd71827"'), ("0x4b", "0x4d"),
            ('0x4b>; status = "okay"', '0x4b>; status = "disabled"'),
            ("0x4d", "0x4b"), ('status = "okay"', 'status = "disabled"'),
            ("interrupt-parent = <22>", "interrupt-parent = <1>"),
            ("interrupt-parent = <1>", "interrupt-parent = <4>"),
            ("wakeup-source;", ""), ("wakeup-source;", "interrupts-extended = <22 62 8>;"),
            ("bd71828@4d {", "other@4a { reg = <0x4b>; }; bd71828@4d {"),
            ("aliases {", "other@1100017f { reg = <0 0x1100017f 0 2>; }; aliases {"),
            ("aliases {", "other@10019000 { reg = <0 0x10019000 0 1>; }; aliases {"),
        ]:
            with self.subTest(before=before, after=after):
                self.assertIn(before, SOURCE)
                data = tree(SOURCE.replace(before, after, 1))
                with self.assertRaises(ValueError):
                    pmic_map.validate(data)

    def test_malformed_capture(self):
        data = tree()
        for broken in (data[:24], data[:-1], data+b"tail", bytes(0x80001),
                       data.replace(b"system-power-controller\0", b"system-power-controllxr\0")):
            with self.assertRaises(ValueError):
                pmic_map.validate(broken)
        for pos, value in [(8, len(data)), (16, 0), (20, 16), (36, 3)]:
            altered = bytearray(data)
            struct.pack_into(">I", altered, pos, value)
            with self.assertRaises(ValueError):
                pmic_map.validate(altered)


if __name__ == "__main__":
    unittest.main()
