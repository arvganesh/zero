"""Terminal fault decoding and read-only simulator RAM checks."""
import mmap
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import battery, fault_record as fault


def record(task=0, code=4, generation=0):
    info = (generation << 16) | (task << 8) | code
    return struct.pack("<4I", 0x5A464C31, info, info ^ 0xFFFFFFFF, 0xA5B9B3CE)


class Decoder(unittest.TestCase):
    def test_blank_and_all_terminal_causes(self):
        self.assertIsNone(fault.decode(bytes(16)))
        self.assertEqual(fault.ADDRESS, 0x402FFFC0)
        self.assertEqual(fault.OFFSET, 0x2FFFC0)
        for task, name in enumerate(("reader", "hash", "panel", "input", "card")):
            generation = 3 if task else 0
            for code in range(2, 7 if task else 6):
                item = fault.decode(record(task, code, generation))
                self.assertEqual(item, dict(task=name, generation=generation,
                                            code=code, cause=item["cause"]))
                self.assertTrue(item["cause"].strip())
        for code in (2, 3, 4, 7, 8, 9, 10):
            item = fault.decode(record(255, code))
            self.assertEqual(item["task"], "kernel")
            self.assertEqual(item["code"], code)
            self.assertEqual(item["generation"], 0)
        self.assertEqual(fault.decode(record(255, 7))["cause"], "UART status timeout")

    def test_impossible_states(self):
        for task, code, generation in ((0, 6, 0), (0, 2, 1), (4, 3, 2), (2, 4, 4),
                                      (255, 4, 1), (255, 5, 0), (255, 6, 0),
                                      (255, 11, 0), (255, 10, 1), (1, 10, 3), (1, 7, 3), (5, 2, 3), (254, 2, 0),
                                      (0, 1, 0), (2, 0, 3), (3, 3, 0x103), (0, 2, 0x100)):
            with self.subTest(task=task, code=code, generation=generation):
                with self.assertRaises(ValueError):
                    fault.decode(record(task, code, generation))

    def test_torn_commits_and_corruption(self):
        data = record(2, 6, 3)
        for n in range(16):
            with self.assertRaises(ValueError):
                fault.decode(data[:n])
        for bad in (data + b"!", bytes(17), None, bytes(4) + data[4:],
                    bytes(4) + data[4:8] + bytes(8), bytes(4) + data[4:12] + bytes(4)):
            with self.assertRaises(ValueError):
                fault.decode(bad)
        for bit in range(128):
            bad = bytearray(data)
            bad[bit // 8] ^= 1 << (bit % 8)
            with self.assertRaises(ValueError):
                fault.decode(bad)


class Monitor(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.ram = self.folder / "ram"
        with self.ram.open("xb") as f:
            f.truncate(1 << 30)

    def write(self, data, offset=0):
        with self.ram.open("r+b") as f:
            f.seek(fault.OFFSET + offset)
            f.write(data)

    def test_only_active_backing_read_only_bounded(self):
        with fault.watch(None):
            pass
        inactive = self.folder / "gauge-ram"
        inactive.write_bytes(b"not active")
        self.write(b"!", -1)
        self.write(b"!", 16)
        self.ram.chmod(0o400)
        with patch.object(mmap, "mmap", wraps=mmap.mmap) as mappings:
            with fault.watch(self.ram):
                pass
            self.assertTrue(mappings.called)
            for call in mappings.call_args_list:
                self.assertEqual(call.kwargs["access"], mmap.ACCESS_READ)
                self.assertEqual(call.kwargs["offset"] + call.args[1], fault.OFFSET + 16)
                self.assertLessEqual(call.args[1], mmap.ALLOCATIONGRANULARITY)

    def test_gauge_selects_backing(self):
        with patch.object(sys, "platform", "darwin"), patch.object(battery, "sample", return_value=0):
            for args, name in (([], "gauge-ram"), (["-machine", "memory-backend=memory"], "ram")):
                with (battery.monitor(args, self.folder) as selected,
                      fault.watch(selected)):
                    self.assertEqual(selected, self.folder / name)
                    with selected.open("r+b") as f:
                        f.seek(battery.OFFSET)
                        f.write(struct.pack("<I", battery.MAGIC | 62))

    def test_stale_valid_and_invalid_block_launch(self):
        for data in (record(), b"secret" + bytes(10)):
            self.write(data)
            with self.assertRaisesRegex(RuntimeError, "Stale") as error:
                with fault.watch(self.ram):
                    self.fail("entered with a stale record")
            self.assertNotIn("secret", str(error.exception))

    def test_report_on_normal_return_only(self):
        self.ram = self.ram.rename(self.folder / "gauge-ram")
        with self.assertRaisesRegex(RuntimeError, "panel.*generation 3.*watchdog"):
            with fault.watch(self.ram):
                self.write(record(2, 6, 3))
        with self.ram.open("rb") as f:
            f.seek(fault.OFFSET)
            self.assertEqual(f.read(16), record(2, 6, 3))
        self.write(bytes(16))
        with self.assertRaisesRegex(OSError, "original failure"):
            with fault.watch(self.ram):
                self.write(record())
                raise OSError("original failure")

    def test_torn_data_redacted(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid") as error:
            with fault.watch(self.ram):
                self.write(b"secret")
        self.assertNotIn("secret", str(error.exception))
        self.assertNotIn(str(self.folder), str(error.exception))

    def test_reject_unsafe_backings(self):
        short = self.folder / "short"
        with short.open("xb") as f:
            f.truncate(fault.OFFSET + 15)
        link = self.folder / "link"
        link.symlink_to(self.ram)
        pipe = self.folder / "pipe"
        os.mkfifo(pipe)
        for path in (short, link, pipe, self.folder, self.folder / "missing"):
            with self.subTest(name=path.name), self.assertRaises(RuntimeError) as error:
                with fault.watch(path):
                    self.fail("entered with an invalid backing")
            self.assertNotIn(str(self.folder), str(error.exception))
        os.link(self.ram, self.folder / "other")
        with self.assertRaises(RuntimeError):
            with fault.watch(self.ram):
                self.fail("entered with a hard link")

    def test_replaced_or_truncated_on_exit(self):
        with self.assertRaises(RuntimeError):
            with fault.watch(self.ram):
                self.ram.rename(self.folder / "prior")
                with self.ram.open("xb") as f:
                    f.truncate(1 << 30)
        with self.assertRaises(RuntimeError):
            with fault.watch(self.ram):
                self.ram.write_bytes(b"")


if __name__ == "__main__":
    unittest.main()
