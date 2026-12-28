"""Offline checks of paired snapshot readback and one-byte fixture controls."""
import json
import os
import struct
import subprocess
import tempfile
from pathlib import Path
import unittest

from . import pdata_trial as trial, toprgu_trace as trace
from .test_stock_geometry import SETUP, BOOT, io
from .test_toprgu_return import alter


class Persistence(unittest.TestCase):
    def test_only_one_filename_byte_normalized(self):
        import hashlib
        from unittest.mock import patch
        # Exercise a filename split at the 4 MiB streaming hash boundary.
        with tempfile.TemporaryDirectory() as tmp, patch.object(trial, "P5", start=3, size=8 << 20):
            path = Path(tmp) / "comparison"
            prefix = bytes((4 << 20) - 1)
            expected = hashlib.sha256(prefix + trial.FILENAME).digest()
            path.write_bytes(prefix + b"x_h.txt")
            self.assertEqual(trial._normalized(path, len(prefix) - 3), expected)
            path.write_bytes(prefix + b"x_m.txt")
            self.assertNotEqual(trial._normalized(path, len(prefix) - 3), expected)
            for pos in (-1, len(prefix) - 2, len(prefix) + 12, 8 << 20):
                with self.subTest(pos=pos), self.assertRaises(RuntimeError):
                    trial._normalized(path, pos)

    def test_bounded_read_only_protocol(self):
        import io

        class Channel:
            def __init__(self, data):
                self.stream, self.sent = io.BytesIO(data), []

            def recv(self, size):
                return self.stream.read(min(size, 31))

            def sendall(self, packet):
                self.sent.append(packet)

        hello = b"NBDMAGICIHAVEOPT" + struct.pack(">H", 3)
        export = struct.pack(">QH", trial.stock.SIZE, 3)
        records = [struct.pack(">IIQ", 0x67446698, 0, i) + data
                   for i, data in enumerate(trial.SAMPLES, 1)]
        peer = Channel(hello + export + b"".join(records))
        self.assertEqual(trial._read_samples(peer), ["unchanged"] * 3)
        self.assertEqual(peer.sent[0], struct.pack(">I8sII4s", 3, b"IHAVEOPT", 1, 4, b"card"))
        commands = [struct.unpack(">IHHQQI", packet) for packet in peer.sent[1:]]
        self.assertEqual(commands, [(0x25609513, 0, 0, i, pos, 4096)
                                    for i, pos in enumerate(trial.SITES, 1)]
                         + [(0x25609513, 0, 2, 0, 0, 0)])
        for bad in (b"", bytes(18), hello + struct.pack(">QH", trial.stock.SIZE, 1),
                    hello + struct.pack(">QH", trial.stock.SIZE - 512, 3)):
            channel = Channel(bad)
            with self.assertRaises(RuntimeError):
                trial._read_samples(channel)
            self.assertLessEqual(len(channel.sent), 1)
        for faulty in (records[1], records[0][:-1], records[0][:16]+bytes([1])*4096,
                       struct.pack(">IIQ", 0x67446698, 5, 1), records[0]*3):
            with self.assertRaises(RuntimeError):
                trial._read_samples(Channel(hello + export + faulty))

    def test_sample_order_and_handle(self):
        start = (SETUP + b"zero_rgu reset 1 0 0 0 0\n" + trace.warm.START + BOOT
                 + trial.MARK + trace.warm.STOP)
        rows = [io(pos, 4096, handle=7) for pos in trial.SITES]
        setup, _ = trial._inspect_trace(start + b"".join(rows))
        self.assertEqual(setup, SETUP)
        for wrong in (rows[::-1], rows[1:], rows*2, rows + [rows[1]],
                      [io(trial.SITES[0], 4096), *rows[1:]],
                      [io(trial.SITES[0], 4096, handle=9), *rows[1:]],
                      [rows[0].replace(b"preadv", b"pwritev"), *rows[1:]],
                      [rows[0].replace(b"bs 0x5", b"bs 0x8"), *rows[1:]]):
            with self.subTest(wrong=wrong), self.assertRaises(RuntimeError):
                trial._inspect_trace(start + b"".join(wrong))

    def test_report(self):
        report = json.loads((Path(__file__).resolve().parents[1] / "docs/pdata-trial.json").read_bytes())
        trial.check_result(report)
        for path, value in (
            ("recovery", "verified"), ("hardware_ready", True), ("verified_backup_bytes", 4096),
            ("reader_launched", True), ("disk_difference_bytes", 0), ("disk_difference_bytes", 2),
            ("cases.absent.snapshot_samples", ["zero", "unchanged", "zero"]),
            ("cases.present.snapshot_samples", ["zero"] * 3), ("cases.present.boot.version_created", True),
            ("cases.absent.boot.version_created", False), ("cases.absent.boot.pdata_created", True),
            ("cases.absent.boot.late.7.discard.requests", 0), ("cases.present.base_unchanged", False),
            ("cases.absent.boot.late.7.write.total_bytes", 512), ("cases.present.boot.final.trim_commands", 0),
            ("cases.absent.boot.final.trim_bytes", 0), ("cases.absent.boot.late.7.discard.total_bytes", 1),
        ):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                trial.check_result(alter(report, path, value))


@unittest.skipUnless(os.getenv("ZERO_TEST_NBD_QEMU"), "requires a local QEMU and private Unix sockets")
class DirectReads(unittest.TestCase):
    def test_sparse_zero_blocks_still_issue_reads(self):
        from .entry_audit import Monitor

        class Stopped(Monitor):
            def checkpoint(self, state):
                current = self.command("query-status")
                if state != "paused" or current["running"] or current["status"] != "prelaunch":
                    raise RuntimeError("Expected a stopped test machine")
                device, = self.command("query-block")
                return (device["inserted"]["node-name"],)

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "empty", str(trial.stock.SIZE)],
                           cwd=folder, timeout=10, check=True)
            args = [os.environ["ZERO_TEST_NBD_QEMU"], "-M", "none", "-nodefaults", "-S", "-display", "none",
                    "-drive", "file=empty,format=qcow2,if=none,id=empty,readonly=on",
                    "-qmp", "stdio", "-trace", "enable=blk_co_p*", "-D", "reads"]
            with subprocess.Popen(args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
                try:
                    mon = Stopped(vm, seconds=30)
                    overlay = mon.checkpoint("paused")
                    self.assertEqual(trial._view(mon, folder, overlay), ["zero"]*3)
                    mon.command("quit")
                    self.assertEqual(vm.wait(timeout=5), 0)
                finally:
                    if vm.poll() is None:
                        vm.kill()
            lines = (folder / "reads").read_bytes().splitlines()
            self.assertEqual(len(lines), 3)
            for offset, line in zip(trial.SITES, lines):
                hit = trial.idle_card.BLOCK.fullmatch(line)
                self.assertIsNotNone(hit)
                self.assertEqual((hit[1], int(hit[4]), int(hit[5])), (b"preadv", offset, 4096))
