"""Host packing, trace coverage and cross-boot native reader tests."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu.test_native_faults import reader_dtb
from qemu import native_image, persistence, ram_shelf as shelf, readiness


class Packing(unittest.TestCase):
    def test_layout_and_limit(self):
        first = bytes(range(256)) * 25
        data = shelf.pack([(0, first), (0, b"end")])
        payload = data[4096:]
        self.assertEqual(data[:20], struct.pack("<8sIII", b"ZERORAM1", 2, 16384, zlib.crc32(payload)))
        self.assertFalse(any(data[20:4096]))
        self.assertEqual(payload, first.ljust(8191) + b"\x0c" + b"end".ljust(8191) + b"\x0c")
        self.assertEqual(len(shelf.pack([(0, b"x")] * 2047)), (16 << 20) - 4096)
        for records in [[], [(0, b"x")] * 2048, [(0, bytes(8192))]]:
            with self.assertRaises(ValueError):
                shelf.pack(records)

    def test_mixed_modes(self):
        for other in ("--ko", "--classic", "--demo", "--arch=arm64"):
            p = subprocess.run([sys.executable, "amaro.py", "reader", "--ram-shelf", other],
                               capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 2)
            self.assertIn(b"--ram-shelf needs", p.stderr)
        for args in (["-kernel", "-bios"], ["-kernel", "-drive"], ["-kernel", "-blockdev"], []):
            with self.assertRaises(ValueError):
                shelf.attach(None, args, None, None, [])

    def test_trace_identifies_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "io"
            path.write_bytes(
                b"memory_region_ops_read cpu 0 mr 0x80 addr 0x11002014 value 0x4 size 4 name 'uart'\n"
                b"memory_region_ops_read cpu 0 mr 0x80 addr 0x11230ffc value 0x1 size 4 name 'mmc'\n"
                b"memory_region_ops_write cpu 0 mr 0x80 addr 0x11cd0000 value 0x1 size 4 name 'other'\n"
                b"memory_region_ops_write cpu 0 mr 0x80 addr 0x0040 value 0x1 size 4 name 'amaro-msdc'\n")
            self.assertEqual(readiness.trace_counts(path), dict(events=4, mmc=3))
            for broken in [b"", b"\n", b"unknown event"]:
                path.write_bytes(broken)
                with self.assertRaises(RuntimeError):
                    readiness.trace_counts(path)


@unittest.skipUnless(sys.platform == "darwin" and
                     (amaro.LIVE_DTB.is_file() or os.getenv("ZERO_SYNTHETIC_DTB") == "1"),
                     "Requires Mac and saved AO5 DTB or ZERO_SYNTHETIC_DTB=1")
class DisklessReader(unittest.TestCase):
    def test_checkpoints_across_storage_modes(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as root:
            dtb = reader_dtb(root)
            profile = Path(root) / "profile"
            for run, diskless, keys in [(0, True, b"rnbznq"), (1, False, b"rnq"), (2, True, b"rq")]:
                guest = Path(root) / f"reader-{run}"
                guest.mkdir()
                with persistence.profile(profile) as session:
                    args = amaro.reading_room(guest, dtb, amaro.DEMO_SHELF,
                                              state=session, ram_shelf=diskless)
                    self.assertEqual("-drive" in args, not diskless)
                    if diskless:
                        self.assertNotIn("-bios", args)
                        self.assertFalse((guest / "room.raw").exists())
                        self.assertEqual((guest / "shelf.bin").stat().st_mode & 0o777, 0o400)
                        trace = guest / "io.log"
                        args += ["-trace", f"enable=memory_region_ops_*,file={trace}"]
                    result = subprocess.run(args + ["-display", "none", "-serial", "stdio", "-nic", "none"],
                                            capture_output=True, check=True, timeout=20, input=keys)
                    log = result.stdout
                    self.assertTrue(log.endswith(b"DONE micro\n"), log)
                    self.assertNotIn(b"ERROR", log)
                    if diskless:
                        self.assertIn(b"PASS RAM shelf records=", log)
                        self.assertEqual(readiness.trace_counts(trace)["mmc"], 0)
                    for line in log.splitlines(keepends=True):
                        session.consume(line)
                    if run == 0:
                        self.assertIn(b"POWER standby key\nPOWER resumed", log)
                    else:
                        for screen in ("Home", "Read"):
                            self.assertIn(f"ROOM {screen} page={run+1} size=1 dark=false marks=1".encode(), log)
            ram = (amaro.OUT / "ram-arm32.elf").read_bytes()
            card = (amaro.OUT / "room-arm32.elf").read_bytes()
            for image, mode in ((ram, True), (card, False)):
                with self.assertRaisesRegex(ValueError, "profile"):
                    native_image.audit(image, ram_shelf=not mode)
                mask = 143 if mode else 15
                wrong = image.replace(native_image.MARKER + bytes([mask]),
                                      native_image.MARKER + bytes([mask ^ 128]))
                with self.assertRaisesRegex(ValueError, "RAM shelf evidence"):
                    native_image.audit(wrong, ram_shelf=not mode)


if __name__ == "__main__":
    unittest.main()
