"""Evidence checks for the power-only and consent-gated virtual USB trial."""
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest
import zlib

from . import cable_trial, ram_shelf, usb_books


class Evidence(unittest.TestCase):
    def test_quiet_rejects_queued_ready(self):
        link, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        with link, peer:
            cable_trial._quiet(link)
            peer.sendall(usb_books.HOST + usb_books.GUEST + usb_books.TYPE + bytes(42))
            with self.assertRaises(RuntimeError):
                cable_trial._quiet(link)

    def test_denials_are_exact_and_require_a_complete_line(self):
        message = "USB denied power-only"
        self.assertEqual(cable_trial._expect(io.BytesIO((message + "\r\n").encode()), message),
                         message)
        for line in (b"", b"USB denied power-only", b"USB denied blocked\n",
                     b"USB denied power-onlyextra\n", b"USB receiving books=1\n"):
            with self.assertRaises(RuntimeError):
                cable_trial._expect(io.BytesIO(line), message)

    def test_generation_change_uses_a_valid_continuation(self):
        data = ram_shelf.pack([(0, bytes(1024) + b"continue")])
        packet = cable_trial._next_chunk(data, 5)
        self.assertEqual(packet[:18], usb_books.GUEST + usb_books.HOST + usb_books.TYPE)
        self.assertEqual(struct.unpack_from("<BBIII", packet, 18),
                         (1, 128, 5120, len(data), zlib.crc32(data[4096:])))
        self.assertEqual(packet[32:], data[5120:6144])
        self.assertTrue(packet[32:].startswith(b"continue"))
        with self.assertRaises(ValueError):
            cable_trial._next_chunk(data, len(data) // 1024)


@unittest.skipUnless(os.getenv("ZERO_BELLATRIX_QEMU") and
                     Path("../pw7-diagnostics/live/hardware.dtb").is_file(),
                     "requires Bellatrix4 and a local AO5 tree")
class VirtualCable(unittest.TestCase):
    def test_power_only_until_consent_and_abort_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report = cable_trial.run(folder, Path(os.environ["ZERO_BELLATRIX_QEMU"]))
            self.assertEqual(report["simulation"], "passed")
            self.assertFalse(report["hardware_ready"])
            self.assertNotIn(tmp, json.dumps(report))
            self.assertEqual(report["reader_sha256"],
                             hashlib.sha256((folder / "usb.elf").read_bytes()).hexdigest())
            self.assertEqual((report["resets"], report["block_devices"],
                              report["packets_before_consent"]), (0, 0, 0))
            admission = report["admission"]
            self.assertEqual(admission["reader_sha256"], report["reader_sha256"])
            self.assertEqual(len(admission["rejected"]), 22)
            self.assertEqual(set(admission["rejected"].values()), {7})
            self.assertEqual(admission["mmio_events"], 0)
            self.assertTrue(admission["writable_image_unchanged"])
            busy = report["busy"]
            self.assertEqual(busy["denied"], ["offline_detector", "dma_busy"])
            self.assertEqual(busy["i2c"]["samples"], 1)
            self.assertTrue(busy["retry_disabled"])
            self.assertEqual(busy["i2c"]["pmic_reads"], 12)
            self.assertEqual(busy["chunks"], 0)
            self.assertTrue(busy["candidate_untouched"])
            self.assertTrue(busy["original_unchanged"])
            self.assertEqual(report["consent"]["denied"],
                             ["detached", "no_power", "power_only", "wet", "unknown",
                              "invalid_generation", "detector_off", "port_mismatch"])
            self.assertEqual(report["consent"]["standby_external"], [True, False, True])
            self.assertEqual(report["power_loss"]["standby_external"], [False, True, False])
            for case in ("consent", "replacement", "link_down", "power_loss"):
                row = report[case]
                success = case == "consent"
                count = 4 if success else 2
                self.assertEqual(row["i2c"]["samples"], count)
                self.assertEqual(row["i2c"]["detector_rx_bytes"], count * 6)
                self.assertEqual(row["i2c"]["latch_reads"], 0)
                self.assertEqual(row["i2c"]["data_writes"], 0)
                self.assertEqual(row["books"], 3 if success else 1)
                self.assertEqual(row["new_book_open"], success)
                self.assertEqual(row["standby"], case != "replacement")
                self.assertEqual((row["original_page"], row["original_marks"]), (2, 1))
                self.assertTrue(row["original_unchanged"])
                self.assertEqual(row["scratch_verified_bytes"], 65536)
                self.assertEqual(row["cleared_candidate_bytes"], 0 if success else 16 << 20)
                if success:
                    self.assertGreater(row["chunks"], 5)
                else:
                    self.assertEqual(row["chunks"], 5)


if __name__ == "__main__":
    unittest.main()
