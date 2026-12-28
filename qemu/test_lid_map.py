"""Generated Hall sensor and wake routes with an optional local capture check."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import lid_map as lid
from qemu.test_display_map import CAPTURE, edit
from qemu.test_light_map import tree
from qemu.test_panel_power_map import FIXTURE as BOARD

FIXTURE = BOARD + """
&pmic { wakeup-source; };
&pins {
    hall_state: eink_hall_pins_default {
        pins_int { pinmux = <0xe00>; input-enable; bias-disable; };
    };
    dock: pogov2irqpinsdefault {
        pins_charge { pinmux = <0xc00>; input-enable; bias-disable; };
        pins_key { pinmux = <0x2400>; input-enable; bias-disable; };
    };
    pull_up: pogokeypinspullup {
        pins { pinmux = <0x2100 0x2200>; input-enable; bias-pull-up; };
    };
    pull_down: pogokeypinspulldown {
        pins { pinmux = <0x2100 0x2200>; input-enable; bias-pull-down; };
    };
};
/ {
    hall: eink_hall {
        compatible = "amzn,hall"; hall_int_n = <&pins 14 0>; enable-active-high;
        pinctrl-names = "default"; pinctrl-0 = <&hall_state>;
    };
    adc: adc@11001000 {
        compatible = "mediatek,mt8512-auxadc", "mediatek,mt2701-auxadc";
        reg = <0 0x11001000 0 0x1000>; clocks = <&infra 23>; clock-names = "main";
        #io-channel-cells = <1>; status = "okay";
    };
    pogo-dock@0 { compatible = "amazon,pogo-dock"; status = "disabled"; };
    pogo: pogo-dock-v2 {
        compatible = "amazon,pogo-dock-v2"; status = "okay"; wakeup-source;
        pinctrl-names = "default", "pull_up", "pull_down";
        pinctrl-0 = <&dock>; pinctrl-1 = <&pull_up>; pinctrl-2 = <&pull_down>;
        pogo,cover-keys = <&keys>; pogo,charge-gpios = <&pins 12 1>;
        pogo,key-gpios = <&pins 36 1>; pogo,enable-charge-gpios = <&pins 8 1>;
        pogo,enable-adc-detect-gpios = <&pins 28 0>;
        io-channels = <&adc 1>; io-channel-names = "pogo_adc_channel";
        keys: gpio-keys {
            compatible = "gpio-keys"; status = "okay";
            btn_up { gpios = <&pins 33 1>; linux,code = <109>; debounce-interval = <20>; };
            btn_down { gpios = <&pins 34 1>; linux,code = <104>; debounce-interval = <20>; };
        };
    };
};
"""

LOG = b"""[    0.100001] hall_probe probed
[    0.100002] of_get_named_gpiod_flags: parsed 'hall_int_n' property of node '/eink_hall[0]' - status (0)
[    0.100003] hall_probe - done
[    0.100004] bd71828-lid-eink_hall bd71828-lid-eink_hall.22.auto: bd71828_probe
[    0.100005] pogo_dock pogo-dock-v2: pogo not available
[    0.100006] input: bd71828-pwrkey as /devices/platform/10019000.i2c/i2c-1/1-004b/gpio-keys.19.auto/input/input5
"""


class LidMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = tree(FIXTURE)

    def reject(self, data):
        with self.assertRaises(ValueError) as err:
            lid.validate(data, LOG)
        self.assertNotRegex(str(err.exception), r"PRIVATE|/|0x")

    def test_separate_routes(self):
        report = lid.validate(self.data, LOG)
        self.assertEqual(report["hall"], dict(provider="SoC", pin=14, flags=0, mux=0, input_enabled=True,
                         bias_disabled=True, enable_active_high=True, wakeup_source=False,
                         interrupt_declared=False, closed_level_verified=False))
        self.assertEqual(report["pin_controller"], dict(base=0x1000b000, size=4096, regmap_base=0x10005000,
                         regmap_size=4096, parent_spi=86, parent_flags=4, parent_intid=118))
        self.assertEqual(report["pmic"], dict(chip="BD71828", bus=1, address=75, irq_pin=62, irq_flags=8,
                                             wakeup_source=True))
        self.assertTrue(report["pogo"]["wakeup_source"])
        self.assertEqual(report["pogo"]["keys"], [dict(pin=33, code=109), dict(pin=34, code=104)])
        self.assertIsNone(lid.validate(self.data)["probes"])
        self.assertTrue(report["probes"]["pogo_reported_unavailable"])
        self.assertTrue(report["probes"]["power_key_registered"])
        self.assertFalse(report["hardware_ready"] or report["suspend_verified"] or report["wake_verified"])
        self.assertFalse(report["probes"]["wake_verified"])

    def test_private_data_and_handle_renumbering(self):
        alternate = tree(FIXTURE + '&pins { phandle = <0x101>; }; &cfg { phandle = <0x102>; };'
                         '/ { arbitrary { secret = "PRIVATE"; }; };')
        result = lid.validate(alternate, b"[    0.000000] PRIVATE\n" + LOG)
        self.assertEqual(lid.validate(self.data, LOG), result)
        # Phandle 1 also appears as the first cell of a two-cell interrupt specifier.
        self.assertEqual(lid.validate(tree(FIXTURE + "&pins { phandle = <1>; };"), LOG), result)
        self.assertNotRegex(json.dumps(result), r"PRIVATE|phandle|serial|/")

    def test_missing_or_disabled(self):
        for node, names in (
                (lid.HALL, "compatible hall_int_n enable-active-high pinctrl-names pinctrl-0"),
                (lid.HALL_STATE + "/pins_int", "pinmux input-enable bias-disable"),
                (lid.PINS, "gpio-controller #gpio-cells mediatek,pctl-regmap interrupt-controller interrupts"),
                (lid.PCTL, "reg compatible"), (lid.GIC, "interrupt-controller reg"), (lid.SYSIRQ, "interrupt-parent"),
                (lid.I2C, "clock-frequency clocks interrupts reg"), (lid.PMIC, "reg wakeup-source interrupt-parent"),
                (lid.POGO, "pogo,cover-keys pogo,key-gpios io-channels wakeup-source"),
                (lid.ADC, "#io-channel-cells clocks"), (lid.KEYS + "/btn_down", "gpios linux,code")):
            for name in names.split():
                with self.subTest(node=node, prop=name):
                    self.reject(edit(self.data, node, name, None))
        for label in ("hall", "cfg", "pins", "hall_state", "sysirq", "gic", "adc", "keys", "pmic",
                      "pogo", "infra", "top", "i2c1wire", "dvs", "dock", "pull_up", "pull_down"):
            with self.subTest(label=label):
                self.reject(tree(FIXTURE + f'&{label} {{ status = "disabled"; }};'))

    def test_ambiguous_or_changed_resources(self):
        for delta in (
                '&hall { interrupts = <14 3>; };', '&hall { wakeup-source; };',
                '&hall { hall_int_n = <&pmic 14 0>; };', '&hall { hall_int_n = <&pins 14 1>; };',
                '&hall { pinctrl-0 = <&unused>; };', '&hall { pinctrl-1 = <&unused>; };',
                '&hall { gpio-hog; };', '&hall_state { pins_int { bias-pull-up; }; };',
                '&hall_state { pins_int { pinmux = <0xe01>; }; };',
                '&pins { mediatek,pctl-regmap = <&infra>; };', '&cfg { reg = <0 0x10005000 0 0x100>; };',
                '&cfg { reg = <0 0x10006000 0 0x1000>; };', '&pins { interrupts = <0 86 8>; };',
                '&pins { interrupt-parent = <&gic>; };', '&sysirq { interrupt-parent = <&pins>; };',
                '&pins { shadow { pins { pinmux = <0xe07>; }; }; };',
                '&pmic { interrupts = <14 8>; };', '&pmic { interrupt-parent = <&pmic>; };',
                '&{/aliases} { i2c4 = "/i2c@10019000"; };', '&{/pogo-dock@0} { status = "okay"; };',
                '&pogo { pogo,cover-keys = <&pins>; };', '&pogo { io-channels = <&adc 0>; };',
                '/ { other { interrupt-parent = <&pins>; child { interrupts = <14 2>; }; }; };',
                '/ { other { interrupt-parent = <&pins>; interrupts = <62 8>; }; };',
                '/ { other { interrupts = <0 86 4>; }; };', '/ { other { interrupts-extended = <&pins 14 2>; }; };',
                '/ { other { reset-gpios = <&pins 50 1 &pins 14 0>; }; };',
                '/ { other { private_key = <&pins 14 0>; }; };', '/ { other { wakeup-source; }; };',
                '/ { other { mediatek,pctl-regmap = <&cfg>; }; };', '/ { other { pinctrl-0 = <&hall_state>; }; };',
                '/ { other { compatible = "PRIVATE", "amzn,hall"; }; };',
                '/ { other { reg = <0 0x10005fff 0 0x40>; }; };',
                '/ { other { reg = <0 0x1000afff 0 0x40>; }; };'):
            with self.subTest(delta=delta):
                self.reject(tree(FIXTURE + delta))

    def test_probe_sequence(self):
        lines = LOG.splitlines(keepends=True)
        for row in lines:
            for replacement in (b"", row + row):
                with self.assertRaises(ValueError):
                    lid.validate_log(LOG.replace(row, replacement))
        for bad in (LOG.replace(b"status (0)", b"status (-1)"), LOG.replace(b"not available", b"available"),
                    LOG.replace(b"1-004b", b"1-004d"), LOG.replace(b"100005", b"100003"),
                    LOG + b"[    0.500000] hall_probe PRIVATE error\n", LOG + b"\0", LOG + b"\xff",
                    None, b"", bytes((4 << 20)+1)):
            with self.assertRaises(ValueError) as err:
                lid.validate_log(bad)
            self.assertNotIn("PRIVATE", str(err.exception))

    def test_bounds_and_duplicate_handles(self):
        for data in (None, b"", bytes(40), self.data[:-1], bytes(0x80001)):
            self.reject(data)
        nodes = lid.ram_map._nodes(self.data)
        self.reject(edit(self.data, lid.PCTL, "phandle", lambda _: nodes[lid.PINS]["phandle"]))

    def test_release_matches_generated_board(self):
        release = Path(__file__).resolve().parents[1] / "docs/lid-map.json"
        self.assertEqual(json.loads(release.read_bytes()), lid.validate(self.data, LOG))

    def test_saved_profile(self):
        log = CAPTURE.parents[1] / "dmesg.txt"
        if not (CAPTURE.is_file() and log.is_file()):
            self.skipTest("requires private AO5 tree and boot log")
        self.assertEqual(lid.validate(lid.panel_power._saved(CAPTURE, 512 << 10),
                                      lid.panel_power._saved(log, 4 << 20)), lid.validate(self.data, LOG))


if __name__ == "__main__":
    unittest.main()
