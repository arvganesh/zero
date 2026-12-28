"""Offline tests against real ARM builds, with no device, QEMU or card image."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import amaro
from qemu import native_image as image, room, fault_record, boot_fit


class ReaderArtifact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Do not replace the caller's final micro executable while switching features.
        cls.out = (Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
                   / "native-image-tests").resolve()
        cls.out.mkdir(exist_ok=True, parents=True)
        cls.tmp = tempfile.TemporaryDirectory(dir=cls.out)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.folder = Path(cls.tmp.name)
        atlas, _ = room.fonts(cls.out)
        env = dict(os.environ, INKLAB_ATLAS=str(atlas), CARGO_TARGET_DIR=str(cls.out))

        def build(features):
            subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--bin",
                            "micro", "--target", "armv7a-none-eabi", "--features", features],
                           cwd=ROOT, env=env, check=True)
            return (cls.out / "armv7a-none-eabi/release/micro").read_bytes()

        cls.bench = build("amaro")
        cls.classic = build("amaro-book")
        cls.ko = build("ko-service")
        cls.native = build("reading-room")
        reset = cls.folder / "reset.bin"
        subprocess.run(["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                        "-C", "panic=abort", "-C", "link-arg=-Tqemu/reset.ld",
                        "-C", "link-arg=--oformat=binary", "-C", "opt-level=s",
                        "qemu/reset.rs", "-o", reset], cwd=ROOT, check=True)
        cls.rom = reset.read_bytes()

    def test_parallel_profiles(self):
        # Cargo uses the same release/micro filename even for incompatible
        # profiles. Each caller must capture and publish the requested ELF.
        fixture = self.folder / "fixture.dtb"
        fixture.write_bytes(struct.pack(">II", 0xd00dfeed, 40) + bytes(32))
        def build(profile):
            return amaro.build(True, dtb=fixture, book=True, atlas=self.out / "room.atlas",
                               ko=profile == "ko", ram_shelf=profile == "ram", rom=profile != "ram")
        with patch.object(amaro, "TARGET", self.out), patch.object(amaro, "OUT", self.folder):
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(build, ("room", "ko", "ram")))
        self.assertEqual((self.folder / "room-arm32.elf").read_bytes(), self.native)
        self.assertEqual((self.folder / "ko-arm32.elf").read_bytes(), self.ko)
        image.audit_file(self.folder / "ram-arm32.elf", ram_shelf=True)

    def test_wrong_cargo_output_is_not_published(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shared = root / "armv7a-none-eabi/release/micro"
            shared.parent.mkdir(parents=True)
            shared.write_bytes(self.ko)
            with (patch.object(amaro, "TARGET", root), patch.object(amaro, "OUT", root),
                  patch.object(subprocess, "run"), self.assertRaisesRegex(ValueError, "profile")):
                amaro.build(True, book=True, atlas=root / "room.atlas")
            self.assertFalse((root / "room-arm32.elf").exists())

    def test_native_identity(self):
        result = image.audit(self.native)
        self.assertEqual(result["profile"], "reading-room")
        self.assertEqual(result["feature_mask"], 15)
        self.assertEqual(result["entry"], 0x40008000)
        self.assertEqual(result["elf_flags"], 0x05000200)
        self.assertEqual(result["file_size"], len(self.native))
        self.assertEqual(result["sha256"], hashlib.sha256(self.native).hexdigest())
        segments = result["segments"]
        self.assertEqual([s["flags"] for s in segments], ["RX", "R", "RW", "RW"])
        self.assertEqual(result["ro_headroom"], 0x40200000 - segments[1]["end"])
        self.assertEqual(fault_record.ADDRESS, image.FAULT_AREA)
        self.assertEqual(result["rw_headroom"], fault_record.ADDRESS - segments[-1]["end"])
        self.assertEqual(segments[-1]["file_size"], 0)
        self.assertGreater(segments[-1]["memory_size"], 0)
        self.assertFalse(result["hardware_ready"])

    def test_wrong_builds_and_renamed_artifacts(self):
        path = self.folder / "native.elf"
        for data, reason in [(self.bench, "benchmark"), (self.classic, "amaro-book"),
                             (self.ko, "ko-service"), (self.rom, "QEMU reset ROM")]:
            with self.subTest(reason=reason):
                path.write_bytes(data)
                with self.assertRaisesRegex(ValueError, reason):
                    image.audit_file(path)
                self.assertEqual(path.read_bytes(), data)

    def test_cli_and_regular_files(self):
        path = self.folder / "image"
        command = [sys.executable, str(ROOT / "qemu/native_image.py"), "--json", str(path)]
        path.write_bytes(self.native)
        self.assertEqual(json.loads(subprocess.check_output(command)), image.audit(self.native))
        path.write_bytes(self.ko)
        result = subprocess.run(command, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("ko-service", json.loads(result.stdout)["error"])
        link = self.folder / "alias"
        link.symlink_to(path)
        fifo = self.folder / "fifo"
        os.mkfifo(fifo)
        for other in (self.folder, link, fifo):
            with self.assertRaisesRegex(ValueError, "regular"):
                image.audit_file(other)

    def test_marker_is_unique_and_in_read_only_data(self):
        marker = image.MARKER
        offset = self.native.index(marker)
        saved = self.native[offset:offset + len(marker) + 1]
        broken = bytearray(self.native)
        broken[offset] = 0
        with self.assertRaisesRegex(ValueError, "marker"):
            image.audit(broken)
        for data in (self.native, broken):
            copy = bytearray(data)
            copy[1024:1024+len(saved)] = saved  # ELF padding is outside the loaded image.
            with self.assertRaisesRegex(ValueError, "marker"):
                image.audit(copy)
        for mask in (0, 7, 31, 47, 79, 143):
            with self.subTest(mask=mask), self.assertRaisesRegex(ValueError, "profile"):
                image.audit(self.native.replace(saved, marker + bytes([mask])))
        # A mislabeled companion build must still be rejected.
        with self.assertRaisesRegex(ValueError, "ko-service"):
            image.audit(self.ko.replace(marker + bytes([31]), saved))
        with self.assertRaisesRegex(ValueError, "library"):
            image.audit(self.bench.replace(marker + bytes([1]), saved))

    def test_bad_headers(self):
        for value in (b"", self.native[:20], self.native[:-1], self.native + b"tail",
                      bytes(image.MAX_BYTES + 1)):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                image.audit(value)
        for offset, fmt, value in [(4, "B", 2), (5, "B", 2), (16, "H", 3), (18, "H", 183),
                                   (24, "I", 0x40080000), (28, "I", 0), (32, "I", 0xffffffff),
                                   (36, "I", 0), (42, "H", 64), (44, "H", 65535),
                                   (46, "H", 0), (48, "H", 0), (50, "H", 0)]:
            data = bytearray(self.native)
            struct.pack_into("<" + fmt, data, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                image.audit(data)

    def test_terminal_record_reserved(self):
        bss = image.audit(self.native)["segments"][-1]
        copy = bytearray(self.native)
        struct.pack_into("<I", copy, 52 + 32 * bss["index"] + 20,
                         fault_record.ADDRESS + 1 - bss["start"])
        with self.assertRaisesRegex(ValueError, "fault record"):
            image.audit(copy)
        with self.assertRaises(ValueError):
            boot_fit.flatten(copy)

    def test_segment_bounds(self):
        # PT_LOAD fields: type, file offset, VA, PA, file bytes, memory bytes,
        # permissions and alignment. Mutate the real linked headers in memory.
        cases = [
            (0, {0: 3}), (0, {6: 7}), (0, {6: 4}), (0, {2: 0x40100000}),
            (0, {4: 0}), (0, {5: 4}), (0, {7: 3}), (1, {1: 4096}),
            (1, {2: 0x40008000, 3: 0x40008000}), (1, {5: 0x200000}),
            (2, {2: 0x401ff000, 3: 0x401ff000}), (2, {4: 0xffffffff}),
            (3, {5: 0xff000}), (3, {5: 0xffffffff}), (3, {4: 16}), (3, {5: 0}),
            (4, {1: 0}), (5, {6: 7}), (6, {2: 0}),
        ]
        for i, changes in cases:
            data = bytearray(self.native)
            for field, value in changes.items():
                struct.pack_into("<I", data, 52 + 32*i + 4*field, value)
            with self.subTest(index=i, fields=changes), self.assertRaises(ValueError):
                image.audit(data)

    def test_section_disagreement(self):
        shoff = struct.unpack_from("<I", self.native, 32)[0]
        for i, field, value in [(1, 2, 7), (1, 3, 0x40008004), (3, 1, 8), (3, 4, 0),
                                (4, 0, 0xffffffff), (5, 5, 16), (7, 4, 0xffffffff)]:
            data = bytearray(self.native)
            struct.pack_into("<I", data, shoff + 40*i + 4*field, value)
            with self.subTest(index=i, field=field), self.assertRaises(ValueError):
                image.audit(data)


if __name__ == "__main__":
    unittest.main()
