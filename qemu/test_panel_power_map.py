"""Generated FP9937 wiring and optional read-only checks of the local AO5 tree."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import panel_power_map as pm
from qemu.test_display_map import CAPTURE, edit
from qemu.test_light_map import SOURCE, tree


# Share the synthetic board and I2C0 from the front light test. All panel
# voltage cells below are invented placeholders, never drive settings.
FIXTURE = SOURCE + """
&{/aliases} { i2c1 = "/i2c@10019000"; };
&pins {
    pinctrl-names = "default"; pinctrl-0 = <&unused>;
    unused: unusedpindefault {};
    i2c1wire: i2c1 { pins_bus { pinmux = <0x4201 0x4301>; input-enable; bias-disable; }; };
    dvs: bd71828default { pins_cmd_dat { pinmux = <0x3b00 0x3c00>; output-high; }; };
    enabled: fitipinsdefault {
        pin_gd { pinmux = <0x100>; bias-pull-up; input-enable; };
        pin_uv { pinmux = <0x4700>; bias-pull-down; input-enable; };
        pin_ts { pinmux = <0x4a00>; output-low; };
    };
    disabled: fitipinsdisabled {
        pin_gd { pinmux = <0x100>; bias-pull-down; input-enable; };
        pin_uv { pinmux = <0x4700>; bias-pull-down; input-enable; };
        pin_ts { pinmux = <0x4a00>; output-low; };
    };
};
/ {
    i2c@10019000 {
        compatible = "mediatek,mt8512-i2c"; reg = <0 0x10019000 0 256 0 0x11000100 0 128>;
        interrupts = <0 127 8>; clock-div = <1>; clocks = <&infra 42 &infra 25>;
        clock-names = "main", "dma"; assigned-clocks = <&top 82>;
        assigned-clock-parents = <&top 46>; clock-frequency = <1000000>;
        #address-cells = <1>; #size-cells = <0>; status = "okay";
        pinctrl-names = "default", "sleep"; pinctrl-0 = <&i2c1wire>; pinctrl-1 = <&i2c1wire>;
        pmic: bd71828@4b {
            compatible = "rohm,bd71828"; reg = <0x4b>; status = "okay";
            interrupt-parent = <&pins>; interrupts = <62 8>;
            interrupt-controller; #interrupt-cells = <2>; pinctrl-names = "default"; pinctrl-0 = <&dvs>;
            gpio-controller; #gpio-cells = <2>; ngpios = <3>;
            gpio-line-names = "DVFS0", "EPDEN", "DVFS1";
            rohm,dvs-vsel-gpios = <&pins 59 0 &pins 60 0>;
            regulators {
                other: LDO2 { regulator-name = "ldo_avcc_touch"; };
                rail: LDO4 {
                    regulator-name = "ldo_dvcc_epd";
                    regulator-min-microvolt = <800000>; regulator-max-microvolt = <3300000>;
                };
            };
        };
        bd71828@4d { compatible = "rohm,bd71828_h"; reg = <0x4d>; status = "okay"; };
    };
};
&{/i2c@11007000} {
    fiti@3C {
        compatible = "fiti,pmic-fp9937"; reg = <0x3c>; status = "okay";
        xon_len = <2510>; xon_delay = <500>; vgh_ext = <0>; vghnm_ext = <1500>;
        vcom = <0>; vgh = <0>; vgl = <0>; vghnm = <0>; vgl_ext = <0>;
        vpos1 = <0>; vpos2 = <0>; vpos3 = <0>; vneg1 = <0>; vneg2 = <0>; vneg3 = <0>;
        epd-pwroff-ms = <0>; epd-eng-mode = <0>; epd_vdd = <3300000>;
        epd-pmic-en = <&pmic 1 0>; epd-en-ts = <&pins 74 0>; epd-pmic-uv = <&pins 71 0>;
        interrupt-parent = <&pins>; interrupts = <1 4>; epd-supply = <&rail>;
        pinctrl-names = "default", "disabled"; pinctrl-0 = <&enabled>; pinctrl-1 = <&disabled>;
    };
};
"""


class PanelPower(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.synthetic = tree(FIXTURE)

    def reject(self, data):
        with self.assertRaises(ValueError) as err:
            pm.validate(data)
        self.assertNotRegex(str(err.exception), r"private|vcom|/|0x")

    def test_devices_and_domains(self):
        report = pm.validate(self.synthetic)
        self.assertEqual(report["status"], "matched")
        for key in ("hardware_ready", "sequencing_verified", "waveform_verified", "calibration_verified"):
            self.assertIs(report[key], False)
        self.assertEqual(report["i2c"], dict(chip="FP9937", address=60, bus=0, clock_hz=400000))
        self.assertEqual(report["enable"], dict(provider="BD71828", line=1, flags=0, name="EPDEN"))
        self.assertEqual(report["interrupt"], dict(provider="SoC", pin=1, flags=4, parent_spi=86, parent_flags=4))
        self.assertEqual(report["pins"], dict(uv=71, ts=74, states=["default", "disabled"]))
        self.assertEqual(report["supply"], dict(chip="BD71828", bus=1, address=75, regulator="LDO4",
                                               min_uv=800000, max_uv=3300000, requested_uv=3300000))
        self.assertEqual([report[k] for k in ("xon_len", "xon_delay", "vgh_ext", "vghnm_ext")],
                         [2510, 500, 0, 1500])
        self.assertNotRegex(json.dumps(report), r"/|phandle|vcom|idme|serial")

    def test_only_shape_of_calibration_cell(self):
        changed = tree(FIXTURE.replace("vcom = <0>", "vcom = <0x12345678>"))
        self.assertEqual(pm.validate(self.synthetic), pm.validate(changed))
        self.reject(tree(FIXTURE.replace("vcom = <0>", "vcom = <0 0>")))
        self.reject(edit(self.synthetic, pm.FITI, "vcom", None))

    def test_missing_timing_and_power_routes(self):
        for node, names in (
                (pm.BUS, "clocks clock-frequency interrupts assigned-clock-parents"),
                (pm.I2C, "reg clocks pinctrl-1 interrupts status"),
                (pm.PMIC, "reg compatible gpio-controller #gpio-cells ngpios gpio-line-names"),
                (pm.FITI, "epd-supply epd-pmic-uv epd-en-ts epd-pmic-en interrupt-parent interrupts "
                          "vgh_ext vghnm_ext xon_len xon_delay epd_vdd epd-eng-mode epd-pwroff-ms"),
                (pm.SUPPLY, "regulator-min-microvolt regulator-max-microvolt regulator-name"),
                (pm.DEFAULT + "/pin_gd", "input-enable bias-pull-up"),
                (pm.DISABLED + "/pin_ts", "output-low"),
                (pm.DISABLED + "/pin_uv", "pinmux bias-pull-down")):
            for key in names.split():
                with self.subTest(node=node, key=key):
                    self.reject(edit(self.synthetic, node, key, None))

    def test_wrong_provider_or_pin_state(self):
        for old, new in (("&pmic 1 0", "&pins 1 0"), ("&pmic 1 0", "&pmic 1 1"),
                         ("&pins 74 0", "&pmic 74 0"), ("&pins 71 0", "&pins 74 0"),
                         ("&rail", "&other"), ("EPDEN", "OTHER"), ("<1 4>", "<1 8>"),
                         ("<&enabled>", "<&disabled>"), ("<&disabled>", "<&enabled>"),
                         ("bias-pull-up; input-enable", "bias-pull-down; input-enable"),
                         ("<0x4a00>; output-low", "<0x4a00>; output-high"),
                         ("<2510>", "<2500>"), ("<500>", "<501>"), ("<1500>", "<1490>"),
                         ("epd_vdd = <3300000>", "epd_vdd = <3500000>"),
                         ("regulator-max-microvolt = <3300000>", "regulator-max-microvolt = <3200000>"),
                         ('regulator-name = "ldo_dvcc_epd"', 'status = "disabled"'),
                         ("pmic-fp9937", "pmic-fp9935")):
            with self.subTest(old=old, new=new):
                self.assertIn(old, FIXTURE)
                self.reject(tree(FIXTURE.replace(old, new)))

    def test_duplicate_or_conflicting_resources(self):
        for additions in ('&{/aliases} { i2c3 = "/i2c@11007000"; };',
                          '&{/i2c@11007000} { second { reg = <0x3c>; }; };',
                          '&{/i2c@10019000} { second { reg = <0x4b>; }; };',
                          '&{/i2c@11007000} { second { reg = <0x3b>; compatible = "fiti,pmic-fp9937"; }; };',
                          '/ { other { epd-pmic-en = <&pmic 1 0>; }; };',
                          '/ { other { reset-gpios = <&pmic 1>; }; };',
                          '&pins { extra { pinmux = <0x4701>; }; };',
                          '&disabled { extra { output-high; }; };',
                          '&rail { regulator-always-on; };',
                          '/ { other { reg = <0 0x110000ff 0 2>; }; };',
                          '/ { other { interrupt-parent = <&pins>; interrupts = <1 2>; }; };',
                          '/ { other { interrupts = <0 127 4>; }; };',
                          '/ { other { reset-gpios = <&pmic 1 0>; }; };',
                          '/ { other { reset-gpios = <&pins 71 0>; }; };',
                          '/ { other { test-supply = <&rail>; }; };',
                          '/ { other { pinctrl-0 = <&enabled>; }; };'):
            with self.subTest(additions=additions):
                self.reject(tree(FIXTURE + additions))

    def test_bounds_and_redaction(self):
        for data in (None, b"", bytes(40), bytes(0x80001), self.synthetic[:-4]):
            self.reject(data)
        self.reject(tree(FIXTURE.replace("EPDEN", "private-device")))

    @unittest.skipUnless(CAPTURE.is_file(), "requires saved AO5 tree")
    def test_saved_tree_and_live_provider_swaps(self):
        data = CAPTURE.read_bytes()
        self.assertEqual(pm.validate(data), pm.validate(self.synthetic))
        nodes = pm.ram_map._nodes(data)
        for key, provider in (("epd-supply", pm.touch_map.LDO2), ("epd-pmic-en", pm.PINS),
                              ("interrupt-parent", pm.PMIC), ("pinctrl-0", pm.DISABLED),
                              ("pinctrl-1", pm.DEFAULT)):
            with self.subTest(key=key):
                self.reject(edit(data, pm.FITI, key, lambda v: nodes[provider]["phandle"] + v[4:]))


if __name__ == "__main__":
    unittest.main()
