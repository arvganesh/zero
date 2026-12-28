"""Check touch routing using only synthetic nodes and in-memory capture edits."""
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import touch_map as tm
from qemu.test_display_map import CAPTURE, edit


def add_flag(data, path, prop):
    """Insert a boolean using an existing string, leaving other properties intact."""
    pos = 0
    for component in path.strip("/").split("/"):
        token = tm._cells(1) + component.encode() + b"\0"
        pos = (data.index(token, pos) + len(token) + 3) & ~3
    strings, = struct.unpack_from(">I", data, 12)
    name = data.index(prop.encode() + b"\0", strings) - strings
    raw = bytearray(data[:pos] + tm._cells(3, 0, name) + data[pos:])
    for index in (4, 12, 36):
        old, = struct.unpack_from(">I", raw, index)
        struct.pack_into(">I", raw, index, old + 12)
    return bytes(raw)


class Bounds(unittest.TestCase):
    def test_invalid_tree(self):
        for data in (None, bytes(39), bytes(40), bytes(0x80001)):
            with self.assertRaises(ValueError):
                tm.validate(data)

    def test_conflicting_resources(self):
        nodes = {tm.PINS: {"phandle": tm._cells(1)}, tm.SYSIRQ: {"phandle": tm._cells(2)}}
        for props in ({"interrupt-parent": tm._cells(1), "interrupts": tm._cells(15, 2)},
                      {"interrupts": tm._cells(0, 117, 8)}, {"reg": tm._cells(1)},
                      {"reg": tm._reg((0x1100017f, 2))}, {"reg": tm._reg((0x1001e0ff, 1))}):
            with self.assertRaises(ValueError):
                tm._conflicts(tm._Route({**nodes, "/other": props}))


@unittest.skipUnless(CAPTURE.is_file(), "Requires the private local AO5 device-tree capture")
class TouchMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = CAPTURE.read_bytes()
        cls.nodes = tm.ram_map._nodes(cls.data)

    def test_resource_report(self):
        report = tm.validate(self.data)
        self.assertFalse(report["hardware_ready"])
        self.assertNotRegex(json.dumps(report), r"/|idme|serial|phandle")
        sensor, bus, irq = report["sensor"], report["i2c"], report["eint"]
        self.assertIsNone(sensor["chip_id_from_tree"])
        self.assertEqual(sensor["alternatives"], {"Parade": 0x24, "Ilitek": 0x62})
        self.assertEqual((sensor["address"], sensor["max_contacts"]), (0x38, 2))
        self.assertEqual(sensor["coordinates"], [0, 0, 1272, 1696])
        self.assertEqual((bus["bus"], bus["base"], bus["size"], bus["clock_hz"]),
                         (2, 0x1001e000, 256, 400000))
        self.assertEqual((bus["dma_base"], bus["dma_size"], bus["spi"], bus["intid"]),
                         (0x11000180, 128, 117, 149))
        self.assertEqual((irq["pin"], irq["trigger"], irq["spi"], irq["intid"]),
                         (15, "falling", 86, 118))
        self.assertEqual(report["reset_gpio"], 20)
        self.assertEqual(report["wake"], dict(sensor_wakeup_source=False, bus_wakeup_source=False,
                                              pmic_wakeup_source=True, system_wake_verified=False))
        self.assertFalse(report["supplies"]["sequencing_verified"])
        self.assertFalse(bus["dma_coherency_verified"])

    def test_ambiguous_wake_and_pin_modes(self):
        for node, flag in ((tm.FTS, "wakeup-source"), (tm.I2C, "wakeup-source"),
                           (tm.PINS, "wakeup-source"), (tm.SLEEP + "/pins_bus", "input-enable"),
                           (tm.PINS + "/ts_int_active/pins_int", "bias-pull-down")):
            data = add_flag(self.data, node, flag)
            self.assertIn(flag, tm.ram_map._nodes(data)[node])
            with self.subTest(node=node, flag=flag), self.assertRaises(ValueError):
                tm.validate(data)

    def test_missing_or_corrupt_routes(self):
        def flip(value):
            return value[:-1] + bytes([value[-1] ^ 1])

        for node, fields in (
                ("/aliases", "i2c2"), (tm.I2C, "compatible reg interrupts clock-frequency clocks "
                 "clock-div assigned-clocks assigned-clock-parents pinctrl-names pinctrl-0 pinctrl-1 status"),
                (tm.FTS, "reg compatible interrupts interrupt-parent vdd-supply vcc_i2c-supply "
                 "focaltech,reset-gpio focaltech,irq-gpio focaltech,max-touch-number "
                 "focaltech,display-coords pinctrl-0 pinctrl-1 pinctrl-2 status"),
                (tm.PARADE, "reg vcc-supply interrupts"), (tm.ILITEK, "reg touch,reset-gpio"),
                (tm.PARADE + "/parade,core", "parade,easy_wakeup_gesture parade,rst_gpio"),
                (tm.PINS, "reg interrupts gpio-controller #gpio-cells #interrupt-cells mediatek,pctl-regmap"),
                (tm.GIC, "reg interrupt-controller"), (tm.SYSIRQ, "interrupt-parent reg"),
                (tm.INFRA, "#clock-cells reg"), (tm.TOP, "reg"), (tm.PCTL, "reg"),
                (tm.SDA_SCL + "/pins_bus", "input-enable pinmux"),
                (tm.SLEEP + "/pins_bus", "input-disable pinmux"),
                (tm.RELEASE + "/pins_rst", "bias-pull-down pinmux"),
                (tm.PINS + "/ts_reset_active/pins_rst", "pinmux bias-disable"),
                (tm.DEFAULT + "/pins_touch_id", "pinmux bias-pull-up"),
                (tm.pmic_map.I2C, "reg clocks"), (tm.PMIC, "reg compatible wakeup-source"),
                (tm.LDO2, "regulator-name regulator-boot-on"), (tm.LDO6, "regulator-max-microvolt")):
            for field in fields.split():
                replace = flip if self.nodes[node][field] else None
                with self.subTest(node=node, field=field), self.assertRaises(ValueError):
                    tm.validate(edit(self.data, node, field, replace))

    def test_wrong_providers_and_aliases(self):
        for node, field, value in (
                (tm.FTS, "vdd-supply", self.nodes[tm.LDO6]["phandle"]),
                (tm.FTS, "pinctrl-0", self.nodes[tm.FTS]["pinctrl-1"]),
                (tm.I2C, "pinctrl-0", self.nodes[tm.SLEEP]["phandle"]),
                (tm.I2C, "reg", tm._reg((0x1001e000, 0x100), (0x11000100, 0x80))),
                (tm.I2C, "clocks", self.nodes[tm.pmic_map.I2C]["clocks"]),
                (tm.LDO2, "phandle", self.nodes[tm.LDO6]["phandle"]),
                (tm.pmic_map.SECONDARY, "reg", tm._cells(0x4b)),
                ("/serial@11002000", "reg", tm._reg((0x110001ff, 2))),
                ("/serial@11002000", "interrupts", tm._cells(0, 86, 4)),
                (tm.PINS + "/eintpd/pins_cmd_dat", "pinmux", tm._cells(15 << 8))):
            with self.subTest(node=node, field=field), self.assertRaises(ValueError):
                tm.validate(edit(self.data, node, field, lambda _: value))

    def test_renumbered_sleep_provider(self):
        def change(_):
            return tm._cells(0x50000)

        moved = edit(self.data, tm.SLEEP, "phandle", change)
        with self.assertRaises(ValueError):
            tm.validate(moved)
        restored = edit(moved, tm.I2C, "pinctrl-1", change)
        self.assertEqual(tm.validate(self.data), tm.validate(restored))


if __name__ == "__main__":
    unittest.main()
