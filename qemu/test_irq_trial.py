"""Check AO5 IRQ fault scope offline, including duplicate values on distinct nodes."""
from pathlib import Path
import subprocess
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import irq_trial, ram_map
from qemu.test_native_faults import DTS

CAPTURE = BASE.parent / "pw7-diagnostics/live/hardware.dtb"
TARGETS = {
    "timer_ppi": ("/timer", "interrupts"),
    "timer_parent": ("/timer", "interrupt-parent"),
    "gic_cells": ("/interrupt-controller@0c000000", "#interrupt-cells"),
    "sysirq_parent": ("/interrupt-controller@10200a80", "interrupt-parent"),
    "sysirq_compatible": ("/interrupt-controller@10200a80", "compatible"),
    "cpu0_compatible": ("/cpus/cpu@0", "compatible"),
    "pinctrl_cells": ("/pinctrl@1000b000", "#interrupt-cells"),
    "root_parent": ("", "interrupt-parent"),
    "psci_method": ("/psci", "method"),
}


def compile_tree(source):
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"], input=source.encode())


class RoutingFaults(unittest.TestCase):
    def check_cases(self, tree):
        from qemu import irq_map
        irq_map.validate(tree)
        locations = {}
        nodes = ram_map._nodes(tree, offsets=locations)
        source = bytearray(tree)
        cases = list(irq_trial.cases(source))
        self.assertTrue(source == tree)  # Never dump a private tree on assertion failure.
        self.assertCountEqual([label for label, _, _ in cases], TARGETS.keys())
        self.assertEqual(len({raw for _, _, raw in cases}), len(TARGETS))
        for label, reason, raw in cases:
            with self.subTest(case=label):
                self.assertEqual(reason, 7)
                self.assertEqual(len(raw), len(tree))
                ram_map._tree(raw)  # Reject for the route, not a damaged memory layout.
                changed = ram_map._nodes(raw)
                path, key = TARGETS[label]
                value = changed[path][key]
                self.assertTrue(value != nodes[path][key])
                if label == "timer_ppi":
                    self.assertEqual(value, bytes.fromhex(
                        "00000001 0000000d 00000f08 00000001 0000000e 00000f08 "
                        "00000001 0000000c 00000f08 00000001 0000000a 00000f08"))
                if label == "psci_method":
                    self.assertEqual(value, b"hvc\0")
                # Repair exactly the declared field. This must restore even the
                # unused padding, name table and raw reservation records.
                start = locations[path, key]
                restored = raw[:start] + nodes[path][key] + raw[start + len(value):]
                self.assertTrue(restored == tree)
                with self.assertRaises(ValueError):
                    irq_map.validate(raw)

    def test_synthetic_tree(self):
        self.check_cases(compile_tree(DTS))

    @unittest.skipUnless(CAPTURE.is_file(), "Private AO5 capture unavailable")
    def test_saved_tree(self):
        self.check_cases(CAPTURE.read_bytes())

    def test_invalid_baseline_rejected_before_first_case(self):
        tree = compile_tree(DTS)
        for bad in (None, tree[:-1], tree.replace(b"smc\0", b"hvc\0"),
                    compile_tree(DTS.replace('method = "smc";', ''))):
            with self.assertRaises(ValueError):
                next(irq_trial.cases(bad))

    def test_duplicate_route_property(self):
        tree = compile_tree(DTS.replace("timer {", "timer { interrupt-parenX = <4>;"))
        self.assertIn(b"interrupt-parenX\0", tree)
        duplicate = tree.replace(b"interrupt-parenX\0", b"interrupt-parent\0")
        with self.assertRaises(ValueError):
            next(irq_trial.cases(duplicate))


if __name__ == "__main__":
    unittest.main()
