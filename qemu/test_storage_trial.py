"""Prove the ARM32 diagnostic stays inside the synthetic table sectors."""
import json
from pathlib import Path
import tempfile
import unittest

from qemu import boot_fit, storage_trial as trial
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS


def pair(arg, command):
    return b"".join(f"memory_region_ops_write cpu 0 mr 0x1 addr {addr:#x} value {value:#x} size 4\n".encode()
                    for addr, value in ((0x11230038, arg), (0x11230034, command)))


class Evidence(unittest.TestCase):
    def test_bounded_commands(self):
        init = b"".join(pair(*params) for params in (
            (0, 0), (0x40ff8000, 0x181), (0, 0x102), (65536, 0x83),
            (65536, 0x109), (65536, 0x387), (0, 0x2000888)))
        reads = pair(0, 0x2000891) + pair(1, 0x2000891)
        trial.check_trace(init, [])
        trial.check_trace(init + reads, [0, 1])
        for bad in (b"", reads, init, init + reads * 2, init + pair(2048, 0x2000891) + reads,
                    init + reads + pair(0, 0x2002898), init + reads.replace(b"cpu 0", b"cpu 1"),
                    init + reads.replace(b"size 4", b"size 2")):
            with self.assertRaises(RuntimeError):
                trial.check_trace(bad, [0, 1])
        for sector in (34, 2048, 28672, 30777310, 30777344, 0xffffffff):
            with self.assertRaises(RuntimeError):
                trial.check_trace(init + pair(sector, 0x2000891), [sector])

    def test_no_firmware_packaging_or_missing_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "test"
            stub.write_bytes(b"ZERO-GPT-RO")
            with self.assertRaisesRegex(ValueError, "direct-load"):
                boot_fit.pack(stub, stub)
        for bad in ([], [b"PASS simulated GPT mirrors partitions=10", b"DONE micro"]):
            with self.assertRaises(RuntimeError):
                trial._inspect(bad, 30777344, True)

    def test_fixture_is_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "dummy"
            card.write_bytes(b"leave alone")
            with self.assertRaises(FileExistsError):
                trial._card(card, trial.fixture.make_metadata())
            self.assertEqual(card.read_bytes(), b"leave alone")

    def test_guest_and_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "public.dtb"
            tree.write_bytes(compile_tree(DTS))
            result = trial.run(tree)
        self.assertNotIn(tmp, json.dumps(result))
        self.assertFalse(result["hardware_ready"])
        self.assertFalse(result["hardware_profile_confirmed"])
        self.assertEqual(result["card_sectors"], 30777344)
        self.assertEqual(result["payload_reads"], 0)
        self.assertEqual(result["write_commands"], 0)
        self.assertEqual(result["rejection_before_read"], ["wrong_capacity", "classic_reader", "reset_rom"])
        self.assertEqual(result["cases"], {
            name: dict(accepted=name == "matching", sector_reads=reads)
            for name, reads in {"matching": 67, "hybrid": 1, "redirected": 2, "tail_crc": 67,
                                "wrong_extent": 67, "wrong_name": 67, "different_mirrors": 67}.items()
        })


if __name__ == "__main__":
    unittest.main()
