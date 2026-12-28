"""No physical USB or network interfaces are used by these tests."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from qemu import boot_fit, ram_shelf, usb_books


class Peer:
    def __init__(self, data, *, mutate=None):
        self.data = data
        self.frames = []
        self.mutate = mutate

    def settimeout(self, seconds):
        assert 0 < seconds <= 6

    def send(self, frame):
        self.frames.append(frame)
        return len(frame)

    def recv(self, capacity):
        if not self.frames:
            reply = bytes(14)
        else:
            index = len(self.frames) * 1024
            reply = struct.pack("<BxIII", 3 if index == len(self.data) else 2,
                                index, len(self.data), zlib.crc32(self.data[4096:]))
        frame = b"\x02ZERO\x02\x02ZERO\x01\x88\xb5ZB01" + reply + bytes(28)
        if self.mutate:
            frame = self.mutate(len(self.frames), frame)
        return frame[:capacity]


class Transfer(unittest.TestCase):
    def setUp(self):
        self.data = ram_shelf.pack([(0, b"One"), (1, b"Two")])

    def test_whole_copy(self):
        peer = Peer(self.data)
        self.assertEqual(usb_books.transfer(peer, self.data), 20)
        for i, frame in enumerate(peer.frames):
            self.assertEqual(frame[:20], b"\x02ZERO\x01\x02ZERO\x02\x88\xb5ZB01\x01\0")
            self.assertEqual(struct.unpack_from("<III", frame, 20),
                             (i*1024, len(self.data), zlib.crc32(self.data[4096:])))
            self.assertEqual(len(frame), 1056)
        self.assertEqual(b"".join(f[32:] for f in peer.frames), self.data)

    def test_acknowledgement_is_exact(self):
        for step in (0, 1, 20):
            for i in range(60):
                def mutate(index, f):
                    return f if index != step else f[:i] + bytes([f[i] ^ 1]) + f[i+1:]
                peer = Peer(self.data, mutate=mutate)
                with self.assertRaises(RuntimeError):
                    usb_books.transfer(peer, self.data)
                self.assertEqual(len(peer.frames), step)
        for mutate in (lambda i, f: f[:-1], lambda i, f: f + bytes(1)):
            with self.assertRaises(RuntimeError):
                usb_books.transfer(Peer(self.data, mutate=mutate), self.data)

    def test_invalid_shelf_never_sent(self):
        for invalid in [b"", self.data[:-1], bytes(len(self.data)), self.data[:-1]+b"!"]:
            peer = Peer(invalid)
            with self.assertRaises(ValueError):
                usb_books.transfer(peer, invalid)
            self.assertFalse(peer.frames)

    def test_direct_load_only(self):
        with tempfile.TemporaryDirectory() as work:
            elf = Path(work) / "usb.elf"
            elf.write_bytes(b"ZERO-USB-ECM")
            with self.assertRaisesRegex(ValueError, "direct-load"):
                boot_fit.pack(elf, None)


class Bellatrix(unittest.TestCase):
    @unittest.skipUnless(os.getenv("ZERO_BELLATRIX_QEMU") and
                         Path("../pw7-diagnostics/live/hardware.dtb").is_file(),
                         "requires Bellatrix4 and an existing local tree")
    def test_virtual_shelf(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            page = folder / "page.png"
            report = usb_books.run(folder, Path(os.environ["ZERO_BELLATRIX_QEMU"]), screen=page)
            self.assertEqual(page.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(page.stat().st_mode & 0o077, 0)
            self.assertTrue(report["matched"])
            self.assertEqual(report["block_devices"], 0)
            self.assertEqual(report["opened_page"], 1)
            self.assertFalse(report["hardware_ready"])
            self.assertEqual(report["chunks"] * 1024, report["shelf_bytes"])
            self.assertEqual(report["same_boot_retries"],
                             [{"disconnect": 5, "interrupted": 5}, {"oversized": 1, "stale": 1}])
            self.assertEqual(report["exhausted"], {"corrupt": report["chunks"], "stale": 1,
                                                   "catalog": report["chunks"]})
            self.assertEqual(report["resets"], 0)
            self.assertEqual(report["slot_verified_bytes"], 16<<20)
            self.assertEqual(report["scratch_verified_bytes"], 65536)
            self.assertEqual(report["rejected_after_chunks"], {"interrupted": 5,
                                                               "corrupt": report["chunks"]})


if __name__ == "__main__":
    unittest.main()
