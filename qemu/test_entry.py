"""Exercise the microkernel's first instructions in isolation on QEMU AO5."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import entry_audit as audit
from qemu.inspect_ao5 import live_collisions


class Occupancy(unittest.TestCase):
    def test_masked_and_incomplete(self):
        for contents in ("00000000-00000000 : Kernel data", "40008000-40ffffff : Kernel code"):
            with self.assertRaises(ValueError):
                live_collisions(contents, [])

    def test_inclusive_ends(self):
        report = "  40008000-40ffffff : Kernel code\n  41100000-41480df7 : Kernel data"
        self.assertEqual(live_collisions(report, [(0x41000000, 0x41100000, "gap")]), [])
        self.assertEqual(live_collisions(report, [(0x40ffffff, 0x41100001, "test")]),
                         [(0x40ffffff, 0x41000000, "test", "Kernel code"),
                          (0x41100000, 0x41100001, "test", "Kernel data")])


class Monitor(unittest.TestCase):
    def test_monitor_timeout_is_not_guest_timeout(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb", buffering=0) as sink:
            sink.write(b'{"QMP":')
            with self.assertRaisesRegex(TimeoutError, "QMP response deadline"):
                audit.Monitor(SimpleNamespace(stdout=source), seconds=0.02)


class Entry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.capture = amaro.LIVE_DTB.read_bytes()
        cls.result = audit.run(cls.root, amaro.QEMU, amaro.LIVE_DTB)
        cls.image = cls.root / "isolated-entry/normal.elf"

    def trial(self, expected, *, before_eret="", change=None):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            root = Path(tmp)
            stub = audit.make_stub(root, before_eret)
            raw = bytearray(self.capture)
            if change:
                change(raw)
            tree = root / "ao5.dtb"
            tree.write_bytes(raw)
            case = audit.trial(root, amaro.QEMU, stub, self.image, tree, expected)
            self.assertEqual(case["code"], expected)

    def test_live_capture_no_io(self):
        evidence = json.loads(json.dumps(self.result))
        self.assertFalse(evidence["hardware_ready"])
        self.assertEqual(evidence["noncontrol_mmio"], 0)
        cases = evidence["cases"]
        self.assertEqual(cases["success"]["status"], "completed")
        for name, code in [("wrong_cpu", 2), ("wrong_cluster", 2), ("high_vectors", 3)]:
            self.assertEqual(cases[name]["code"], code)
            self.assertEqual(cases[name]["stack_pointer"], 0)
        self.assertEqual(cases["bad_argument"]["code"], 4)
        self.assertEqual(cases["bad_header"]["code"], 6)
        self.assertEqual(cases["bad_tree"]["code"], 7)
        self.assertEqual(cases["bad_header"]["stack_pointer"], 0)
        self.assertEqual(cases["bad_tree"]["stack_pointer"], audit.TOP)

    def test_fault_and_deliberate_wait(self):
        self.assertTrue(self.result["fault_observed"])
        self.assertTrue(self.result["timeout_observed"])
        fault = self.result["cases"]["fault"]
        self.assertEqual(fault["exception_mode"], "UND")
        self.assertEqual(fault["previous_mode"], "SVC")
        wait = self.result["cases"]["timeout"]
        self.assertFalse(wait["terminal_marker"])
        self.assertGreaterEqual(wait["wait_ms"], 200)
        self.assertEqual(wait["stack_pointer"], audit.TOP)

    def test_compiled_diagnostic(self):
        layout = self.result["diagnostic"]
        self.assertEqual(layout["entry"], 0x40008000)
        self.assertEqual(layout["stack_start"], 0x40014000)
        self.assertEqual(layout["stack_end"], 0x40018000)
        self.assertEqual([s["flags"] for s in layout["segments"]], ["RX", "R", "RW"])
        self.assertEqual(layout["segments"][-1]["file_size"], 0)
        self.assertEqual(layout["segments"][-1]["memory_size"], 16384)
        data = self.image.read_bytes()
        shoff, = struct.unpack_from("<I", data, 32)
        for offset, value in [
            (24, 0x40008004), (52 + 24, 7), (52 + 32 + 8, 0x40014004),
            (52 + 64 + 16, 4), (52 + 64 + 20, 16380), (52 + 64 + 24, 5),
            (52 + 96 + 24, 7), (shoff + 40*4 + 4, 1), (shoff + 40*4 + 20, 0),
        ]:
            modified = bytearray(data)
            struct.pack_into("<I", modified, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                audit.audit_probe(modified)
        with self.assertRaises(ValueError):
            audit.audit_probe(data[:-1])

    def test_stock_uboot_and_dt_only_ids(self):
        def bad_version(raw):
            raw[20:24] = bytes(4)

        # Observed at PC 0x40008000 in the stock AO5 5.20.3 emulation.
        psr = "    mov x10, #0x1d3\n    movk x10, #0x6000, lsl #16\n    msr spsr_el2, x10"
        for value in ("0", "-1"):
            with self.subTest(machine_id=value):
                setup = psr + f"\n    mov w1, #{value}"
                self.trial(0, before_eret=setup)
                self.trial(7, before_eret=setup, change=bad_version)

    def test_trace_works(self):
        case = self.result["cases"]["control"]
        self.assertEqual((case["mmio_reads"], case["mmio_writes"]), (1, 0))
        read = "memory_region_ops_read cpu 0 mr 0xabcd addr 0x11002014 value 0x60 size 4 name 'serial'\n"
        for trace in ("", read*2, read.replace("read", "write"), read.replace("11002014", "14000000")):
            with self.assertRaises(ValueError):
                audit.check_trace(trace, control=True)
        with self.assertRaises(ValueError):
            audit.check_trace(read)

    def test_bad_handoff(self):
        for status, instruction in [(1, "mov x10, #0x113\n    msr spsr_el2, x10"), (4, "mov w0, #1"),
                                    (4, "mov w1, #1"), (4, "mov w1, #-2"), (5, "mov w2, #0")]:
            with self.subTest(instruction=instruction):
                self.trial(status, before_eret="    " + instruction)

    def test_bad_tree(self):
        for offset, data, status in [(0, b"BAD!", 6), (4, bytes(4), 6),
                                     (4, (0x80001).to_bytes(4, "big"), 6), (20, bytes(4), 7)]:
            with self.subTest(offset=offset, data=data):
                def modify(raw):
                    raw[offset:offset + 4] = data
                self.trial(status, change=modify)


if __name__ == "__main__":
    unittest.main()
