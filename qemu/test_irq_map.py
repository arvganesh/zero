"""Validate AO5 interrupt and CPU routing using disposable in-memory trees."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import irq_map as irq
from qemu.test_display_map import edit
from qemu.test_native_faults import DTS


def compile_tree(source):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                   input=source.encode(), stderr=subprocess.PIPE)


def with_property(path, prop):
    marker = (path.rsplit("/", 1)[-1] or "/") + " {"
    if DTS.count(marker) != 1:
        raise AssertionError("Ambiguous synthetic node")
    return compile_tree(DTS.replace(marker, marker + " " + prop + ";"))


class InterruptMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = compile_tree(DTS)

    def test_exact_public_report(self):
        self.assertEqual(irq.validate(self.tree), {
            "hardware_ready": False, "storage_binding": "falcon_blk", "cpu_count": 2, "boot_cpu": 0,
            "timer_hz": 13_000_000, "virtual_timer_ppi": 11, "touch_eint": 15,
            "intids": dict(maintenance=25, virtual_timer=27, uart=56, eint=118,
                           i2c2=149, mmc=52, wb_frame_done=204, lut_frame_done=216, lut_release=215),
        })

    @unittest.skipUnless(amaro.LIVE_DTB.is_file(), "Requires saved AO5 DTB")
    def test_saved_tree_matches_the_synthetic_routes(self):
        data = amaro.LIVE_DTB.read_bytes()
        report = irq.validate(data)
        self.assertEqual(report, irq.validate(self.tree))
        self.assertNotRegex(json.dumps(report), r"/|serial|idme|phandle")
        for path, prop in [("/timer", "interrupts"), ("/psci", "method"),
                           (irq.GIC, "interrupts"), (irq.SYSIRQ, "reg"),
                           (irq.PINS, "interrupt-controller"), (irq.TOUCH, "interrupt-parent")]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                irq.validate(edit(data, path, prop, None))

    def test_emulator_binding_is_distinct(self):
        mmc = '"mediatek,mt8518-mmc", "mediatek,mt8516-mmc"'
        actual = irq.validate(compile_tree(DTS.replace('"falcon_blk"', mmc)))
        self.assertEqual(actual, dict(irq.validate(self.tree), storage_binding="simulated_mmc"))
        for other in ('"mediatek,mt8518-mmc"', '"falcon_blk", "generic"', '"other"'):
            with self.assertRaises(ValueError):
                irq.validate(compile_tree(DTS.replace('"falcon_blk"', other)))

    def test_malformed_or_truncated_input(self):
        for data in [None, "text", b"", bytes(40), bytes(0x80001),
                     self.tree[:-1], self.tree + b"x", bytes(4) + self.tree[4:]]:
            with self.assertRaises(ValueError):
                irq.validate(data)
        for offset, value in [(8, 0xffffffff), (16, 12), (28, 1), (32, 0xffffffff), (36, 1)]:
            raw = bytearray(self.tree)
            struct.pack_into(">I", raw, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                irq.validate(raw)

    def test_required_properties_and_disabled_resources(self):
        for path, expected in irq._EXPECTED.items():
            with self.subTest(path=path), self.assertRaises(ValueError):
                irq.validate(with_property(path, 'status = "disabled"'))
            if not path:
                continue  # Root has no component name for edit().
            for key in expected:
                with self.subTest(node=path, removed=key), self.assertRaises(ValueError):
                    irq.validate(edit(self.tree, path, key, None))
                if expected[key]:
                    with self.subTest(node=path, changed=key), self.assertRaises(ValueError):
                        irq.validate(edit(self.tree, path, key, lambda v: v[:-1] + bytes([v[-1] ^ 1])))
        for old, new in [('interrupt-parent = <1>;', 'interrupt-parent = <4>;'),
                         ('"mediatek,mt8110"', '"private-fixture-value"'),
                         ("#address-cells = <2>", "#address-cells = <1>"),
                         ("#size-cells = <2>", "#size-cells = <1>"),
                         ("1 11 0xf08", "1 12 0xf08"), ("184 8 0 183", "183 8 0 184")]:
            self.assertIn(old, DTS)
            with self.assertRaises(ValueError) as error:
                irq.validate(compile_tree(DTS.replace(old, new, 1)))
            self.assertNotIn("private-fixture-value", str(error.exception))

    def test_inherited_routes_and_overrides(self):
        for path in (irq.UART, irq.PINS, irq.HWT, irq.MMC, irq.I2C):
            for parent in (1, 4):
                with self.subTest(path=path, parent=parent), self.assertRaises(ValueError):
                    irq.validate(with_property(path, f"interrupt-parent = <{parent}>"))
        for path, override in [
            ("", "interrupt-map-mask = <0>"),
            (irq.SYSIRQ, "interrupt-map = <1>"),
            (irq.GIC, "interrupt-map-pass-thru = <1>"),
            (irq.TOUCH, "interrupts-extended = <22 15 2>"),
            ("/timer", "interrupt-affinity = <1>"),
            (irq.MMC, "interrupt-controller"),
            (irq.I2C, "#interrupt-cells = <3>"),
        ]:
            with self.subTest(path=path, override=override), self.assertRaises(ValueError):
                irq.validate(with_property(path, override))

    def test_handle_aliases_and_extra_cpus(self):
        high = with_property("/chosen", "phandle = <255>")
        self.assertEqual(irq.validate(high), irq.validate(self.tree))
        for handle in (0, 256, 0xffffffff):
            with self.subTest(handle=handle), self.assertRaises(ValueError):
                irq.validate(edit(high, "/chosen", "phandle", lambda _: struct.pack(">I", handle)))
        with self.assertRaises(ValueError):
            irq.validate(with_property("/chosen", "linux,phandle = <99>"))
        for path, handle in [(irq.GIC, 4), (irq.PINS, 22), (irq.SYSIRQ, 1)]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                irq.validate(with_property(path, f"linux,phandle = <{handle}>"))
            for name in ("phandle", "linux,phandle"):
                raw = with_property("/chosen", name + " = <999>")
                with self.subTest(path=path, alias=name), self.assertRaises(ValueError):
                    irq.validate(edit(raw, "/chosen", name, lambda _: struct.pack(">I", handle)))
        for node in ("cpu@2 { reg = <2>; }", 'another { device_type = "cpu"; }'):
            with self.subTest(node=node), self.assertRaises(ValueError):
                irq.validate(compile_tree(DTS.replace("cpu@0 {", node + "; cpu@0 {", 1)))


if __name__ == "__main__":
    unittest.main()
