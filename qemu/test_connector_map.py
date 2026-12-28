"""Independent connector fixture layered on the synthetic USB controller tree."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qemu import connector_map, test_usb_map


PINS = """
        wire: i2c0 { pins_bus { pinmux = <0x4001 0x4101>; input-enable; bias-disable; }; };
        det: max20342_chg_det_pins_default {
            pins_usbdet_int { pinmux = <0x2b00>; input-enable; bias-disable; };
            pins_sbu_pd_en { pinmux = <0x1100>; bias-disable; };
        };
        kpd: kpddefault {
            pins_cols { pinmux = <0x2a01 0x2b01>; input-enable; bias-pull-up = <101>; };
        };
"""
DEVICES = """
    aliases { i2c0 = "/i2c@11007000"; };
    keypad@10010000 {
        compatible = "mediatek,mt8512-kp", "mediatek,kp";
        reg = <0 0x10010000 0 0x1000>; status = "okay";
        pinctrl-names = "default"; pinctrl-0 = <&kpd>;
    };
    i2c@11007000 {
        compatible = "mediatek,mt8512-i2c"; reg = <0 0x11007000 0 256 0 0x11000080 0 128>;
        interrupts = <0 23 8>; clock-div = <1>; clocks = <&infra 41 &infra 25>;
        clock-names = "main", "dma"; assigned-clocks = <&top 82>;
        assigned-clock-parents = <&top 46>; clock-frequency = <400000>;
        #address-cells = <1>; #size-cells = <0>; status = "okay";
        pinctrl-names = "default", "sleep"; pinctrl-0 = <&wire>; pinctrl-1 = <&wire>;
        max20342@35 {
            compatible = "maxim,max20342"; interrupt-parent = <&pins>; interrupt-controller;
            pinctrl-names = "default"; pinctrl-0 = <&det>;
            chg_det_int = <&pins 43 1>; chg_det_ceb = <&pins 16 1>; sbu_mos_en = <&pins 17 0>;
            reg = <0x35>; status = "okay";
        };
    };
"""
SOURCE = test_usb_map.SOURCE.replace("vbus:", PINS + "vbus:").replace("iddig:", DEVICES + "iddig:")


def trace():
    lines = ["max20342 is in low power state", "max20342 0-0035: max20342 revision ID 1"]
    lines.extend(f"of_get_named_gpiod_flags: parsed '{name}' property of node "
                 "'/i2c@11007000/max20342@35[0]' - status (0)"
                 for name in ("chg_det_int", "chg_det_ceb", "sbu_mos_en"))
    lines += """extcon-usb-gpio extcon_iddig: GPIO lookup for consumer id
extcon-usb-gpio extcon_iddig: using device tree for GPIO lookup
of_get_named_gpiod_flags: can't parse 'id-gpios' property of node '/extcon_iddig[0]'
of_get_named_gpiod_flags: can't parse 'id-gpio' property of node '/extcon_iddig[0]'
extcon-usb-gpio extcon_iddig: using lookup tables for GPIO lookup
extcon-usb-gpio extcon_iddig: No GPIO consumer id found
extcon-usb-gpio extcon_iddig: GPIO lookup for consumer vbus
extcon-usb-gpio extcon_iddig: using device tree for GPIO lookup
of_get_named_gpiod_flags: parsed 'vbus-gpios' property of node '/extcon_iddig[0]' - status (0)""".splitlines()
    offline = """max20342_inquiry_charging_current:692 cci_stat=0b00
max20342 allowable current: 0
max20342_inquiry_charger_type:714 chg_type=0b00 pr_chg_type=0b000
charger_hal_charger_update_status: Charger online: 0, type: 0, current_limit: 500.""".splitlines()
    online = """max20342_inquiry_charging_current:692 cci_stat=0b11
max20342 allowable current: 3000
max20342_inquiry_charger_type:714 chg_type=0b10 pr_chg_type=0b000
charger_hal_charger_update_status: Charger online: 1, type: 6, current_limit: 3000.
max20342_update_chg_state:888 bitflags: 0x02
max20342 cable in
CDP detected, force switch to USB""".splitlines()
    irq = "max20342 ISR is triggered"
    schedule = "Trigger detect_moist_worker"
    lines += offline + ["max20342_update_chg_state:928 bitflags: 0x00", schedule]
    lines += ["detect_moist_worker", "moist_det_man is set", irq, "Finite/Open: " + schedule] * 6
    start = "mtu3 11211000.usb: gadget (high-speed) pullup D+"
    stop = start[:-1] + "-"
    reset = "mtu3 11211000.usb: gadget RESET"
    for repeat in [1, 2, 2, 2, 2, 2, 2]:
        lines += [irq] * 3 + online + [irq, start, reset, stop, start] + [reset] * repeat
        lines += [stop, irq] + offline + ["max20342_update_chg_state:928 bitflags: 0x03",
                                          "max20342 cable out", irq, schedule]
    time = 0
    log = []
    for text in lines:
        time += 20_100_000 if text == "detect_moist_worker" else 1000
        log.append(f"[ {time // 1000000}.{time % 1000000:06d}] {text}\n")
    return "".join(log).encode("ascii")


class ConnectorMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.log = test_usb_map.tree(SOURCE), trace()

    def test_report(self):
        report = connector_map.validate(self.raw, self.log)
        self.assertEqual((report["bus"], report["address"], report["revision"]), (0, 53, 1))
        self.assertEqual((report["interrupt_gpio"], report["ceb_gpio"], report["sbu_mos_gpio"]), (43, 16, 17))
        self.assertTrue(report["keypad_pin_overlap"] and report["shared_extcon_vbus"])
        self.assertEqual((report["cdp_cycles"], report["moisture_checks"]), (7, 6))
        self.assertEqual(report["archived_debounce_ms"], 20)
        self.assertFalse(report["hardware_ready"])
        for key in ("debounce", "pin_ownership", "wet_response", "power_only", "enumeration", "physical_current"):
            self.assertFalse(report[key + "_verified"])

    def test_redaction_and_renumbering(self):
        new = SOURCE.replace("aliases {", 'other { phandle = <1>; data = "PRIVATE"; }; aliases {')
        result = connector_map.validate(test_usb_map.tree(new), b"[ 0.000000] PRIVATE\n" + self.log)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(result, connector_map.validate(self.raw, self.log))

    def test_route_drift(self):
        for old, new in (
            ("i2c0 =", "i2c1 ="), ("<0x35>", "<0x36>"), ("400000>", "100000>"),
            ("0 23 8", "0 23 4"), ("&infra 41", "&top 41"), ("&wire", "&vbus"),
            ("maxim,max20342", "PRIVATE"), ("&pins 43 1", "&pins 44 1"),
            ("&pins 17 0", "&pins 17 1"), ("chg_det_ceb = <&pins 16 1", "chg_det_ceb = <&pins 16 0"),
            ("vbus-gpios = <&pins 16 1", "vbus-gpios = <&pins 16 0"), ("&det", "&kpd"),
            ("0x2b01", "0x2b00"), ("0x2b00", "0x2b01"), ("0x1100>", "0x1000>"),
            ("max20342@35 {", "fake@36 { reg = <0x35>; }; max20342@35 {"),
            ("max20342@35 {", "max20342@35 { debounce-ms = <7>;"),
            ("aliases {", 'dup { compatible = "maxim,max20342"; }; aliases {'),
            ("aliases {", "dup { interrupts = <0 23 4>; }; aliases {"),
            ("aliases {", "dup { interrupt-parent = <&pins>; interrupts = <43 2>; }; aliases {"),
            ("aliases {", "dup { reset-gpios = <&pins 17 0>; }; aliases {"),
            ("wire: i2c0 {", "dup { pinmux = <0x2b01>; }; wire: i2c0 {"),
            ("aliases {", "dup@11007000 { reg = <0 0x11007000 0 4>; }; aliases {"),
        ):
            with self.subTest(old=old):
                self.assertIn(old, SOURCE)
                raw = test_usb_map.tree(SOURCE.replace(old, new, 1))
                with self.assertRaises(ValueError) as caught:
                    connector_map.validate(raw, self.log)
                self.assertNotIn("PRIVATE", str(caught.exception))

    def test_trace_drift(self):
        for old, new in (
            (b"revision ID 1", b"revision ID 2"), (b"0-0035", b"0-0034"), (b"status (0)", b"status (-1)"),
            (b" 20.", b" 10."), (b" 0.002000", b" 0.001000"), (b"Finite/Open", b"PRIVATE"),
            (b"cci_stat=0b11", b"cci_stat=0b00"), (b"chg_type=0b10", b"chg_type=0b11"),
            (b"current_limit: 3000", b"current_limit: 100"), (b"CDP detected", b"DCP detected"),
            (b"cable in", b"wet cable in"), (b"cable out", b"cable in"), (b"pullup D+", b"pullup D-"),
            (b"gadget RESET", b"gadget UNKNOWN"), (b"vbus-gpios", b"id-gpios"),
        ):
            with self.subTest(old=old):
                self.assertIn(old, self.log)
                with self.assertRaises(ValueError) as caught:
                    connector_map.validate(self.raw, self.log.replace(old, new, 1))
                self.assertNotIn("PRIVATE", str(caught.exception))

    def test_invalid_or_incomplete(self):
        for log in (b"", None, b"\xff", self.log[:-10], self.log * 2, self.log + b"\0",
                    self.log + b"[ 999.000000] Sent wet uevent\n", bytes((4 << 20) + 1)):
            with self.assertRaises(ValueError):
                connector_map.validate(self.raw, log)
        for tree in (None, self.raw[:-1], bytes(0x80001)):
            with self.assertRaises(ValueError):
                connector_map.validate(tree, self.log)

    def test_capture_if_present(self):
        base = ROOT.parent / "pw7-diagnostics"
        tree, log = base / "live/hardware.dtb", base / "dmesg.txt"
        if not tree.is_file() or not log.is_file():
            self.skipTest("Private AO5 tree and boot log are optional")
        self.assertEqual(connector_map.validate(tree.read_bytes(), log.read_bytes()),
                         connector_map.validate(self.raw, self.log))


if __name__ == "__main__":
    unittest.main()
