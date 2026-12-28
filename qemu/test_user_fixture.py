"""Independent witnesses for the generated ext4 image and its read plan."""
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from qemu import book_image, user_fixture as f
from stock.arm32 import gpt, layout


def sample():
    return bytes(32768) + b"X" * f.BLOCK + bytes(f.IMAGE-32768-f.BLOCK) + b"Y" * (3*f.BLOCK)


class UserFixture(unittest.TestCase):
    def test_sparse_disk_layout_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = f.build(folder, sample())
            self.assertEqual(list(folder.iterdir()), [result.path])
            self.assertEqual(stat.S_IMODE(result.path.stat().st_mode), 0o400)
            self.assertEqual(result.path.stat().st_size, 16 << 30)
            self.assertLess(result.path.stat().st_blocks * 512, 129 << 20)
            self.assertIn("snapshot=on", book_image.drive(result.path)[1])
            self.assertEqual(result.depth, 0)
            self.assertEqual(f.FS_LBA, 6_897_680)
            self.assertEqual(f.BLOCKS, 2_984_953)
            self.assertEqual(f.END_LBA - (f.FS_LBA + f.BLOCKS * 8), 7)
            plan = (2, 3, 8, *range(16, 24), 24, 32, *range(216, 224), 37, *range(256, 288))
            self.assertEqual(result.order, tuple(6_897_680 + s for s in plan))
            self.assertEqual(frozenset(result.order), result.sectors)
            self.assertEqual(result.payload_sectors, frozenset(result.order[-32:]))
            with result.path.open("rb") as raw:
                def read(offset, length):
                    return os.pread(raw.fileno(), length, offset)

                self.assertTrue(gpt.validate(read)["mirror_match"])
                for start, end, _ in layout.CAPTURE[:-1]:
                    self.assertEqual(read(start*512, 512), bytes(512))
                    self.assertEqual(read((end-1)*512, 512), bytes(512))
                self.assertEqual(read(6_897_664*512, 8192), bytes(range(256))*32)
                self.assertEqual(read(f.FS_START + 1024 + 56, 2), b"\x53\xef")
                self.assertEqual(read(f.FS_START + 1024 + 92, 12), struct.pack("<3I", 0, 0x42, 3))
                self.assertEqual(read(f.FS_START + 32*4096, 4*4096), b"X"*4096 + b"Y"*12288)
                self.assertEqual(read(f.FS_START + f.BLOCKS*4096, 7*512), bytes(7*512))
                self.assertEqual(read(layout.CAPACITY*512, 512), bytes(512))
                self.assertEqual(result.mutations["damaged_shelf"][0], f.FS_START + 33*4096 + 16)
                self.assertEqual(len(result.mutations), 10)
                for name, (pos, value) in result.mutations.items():
                    with self.subTest(case=name):
                        self.assertNotEqual(read(pos, len(value)), value)
                        self.assertIn(pos // 512, result.sectors)
                        self.assertEqual(pos // 512 in result.payload_sectors, name.startswith("damaged_"))

    def test_fragmentation_and_two_leaf_blocks(self):
        # 384 extents exceed a single leaf's capacity of 340 entries.
        payload = (b"X"*4096 + bytes(4096))*384 + b"Y"*12288
        with tempfile.TemporaryDirectory() as tmp:
            result = f.build(Path(tmp), payload)
            self.assertEqual(result.depth, 1)
            self.assertEqual(len(result.order), len(result.sectors))
            self.assertEqual(len(result.payload_sectors), 387 * 8)
            self.assertEqual(len(result.sectors - result.payload_sectors), 22 + 16)
            self.assertNotIn(result.extent // 512, result.payload_sectors)
            self.assertEqual(result.order[22], result.extent // 512)
            with result.path.open("rb") as raw:
                chunks = [os.pread(raw.fileno(), 512, lba*512) for lba in result.order[38:]]
                self.assertEqual(b"".join(chunks), b"X"*(384*4096) + b"Y"*12288)

    def test_rom_replays_debugfs_order(self):
        # Cross-check actual mke2fs bytes, including multiple extent leaves
        # and a full-size file. The Rust process receives only the planned
        # reads on stdin and compares every requested relative sector.
        with tempfile.TemporaryDirectory() as tmp:
            replay = Path(tmp) / "replay"
            subprocess.run(["rustc", "--edition", "2024", "-Dwarnings",
                            Path(__file__).with_name("user_replay.rs"), "-o", replay], check=True)
            for payload in (sample(), (b"X"*4096 + bytes(4096))*384 + b"Y"*12288,
                            bytes(range(256))*(((19 << 20) - 4096)//256)):
                with self.subTest(size=len(payload)), tempfile.TemporaryDirectory(dir=tmp) as folder:
                    result = f.build(Path(folder), payload)
                    stream = bytearray(struct.pack("<I", len(payload)))
                    with result.path.open("rb") as raw:
                        for lba in result.order:
                            stream.extend(struct.pack("<I", lba - f.FS_LBA))
                            stream.extend(os.pread(raw.fileno(), 512, lba*512))
                    complete = subprocess.run([replay], input=stream, stdout=subprocess.PIPE, check=True)
                    self.assertTrue(complete.stdout == payload)
                    failed = subprocess.run([replay], input=stream[:-1], stdout=subprocess.PIPE)
                    self.assertEqual((failed.returncode, failed.stdout), (2, b""))

    def test_require_entry_shelf_and_final_blocks(self):
        for block in (8, 768, 770):
            data = bytearray(sample())
            data[block*f.BLOCK:(block+1)*f.BLOCK] = bytes(f.BLOCK)
            with self.subTest(block=block), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(ValueError, "Missing executable"):
                    f.build(Path(tmp), bytes(data))
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_unknown_fault_leaves_no_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "Unknown simulated"):
                f.build(Path(tmp), sample(), damage="unknown")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_inputs_do_not_overwrite_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(f, "_format") as make:
            folder = Path(tmp)
            for payload in (b"", sample()[:-1], sample() + bytes(4096),
                            bytes(19 << 20), bytes(20 << 20), bytearray(sample())):
                with self.assertRaises(ValueError):
                    f.build(folder, payload)
            folder.chmod(0o755)
            with self.assertRaises(ValueError):
                f.build(folder, sample())
            folder.chmod(0o700)
            previous = folder / "guest.raw"
            previous.write_bytes(b"existing")
            with self.assertRaises(ValueError):
                f.build(folder, sample())
            self.assertEqual(previous.read_bytes(), b"existing")
            make.assert_not_called()

    def test_refuse_links_and_failed_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            private = folder / "private"
            private.mkdir(mode=0o700)
            link = folder / "alias"
            link.symlink_to(private, target_is_directory=True)
            with self.assertRaises(ValueError):
                f.build(link, sample())
            with patch.object(f, "_inspect", side_effect=ValueError("fault")), self.assertRaises(ValueError):
                f.build(private, sample())
            self.assertEqual(list(private.iterdir()), [])

    def test_refuse_excessive_sparse_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (folder / "sparse").open("xb+") as stream:
                stream.truncate(f.BLOCKS * f.BLOCK)
                with patch.object(os, "lseek", side_effect=[0, f.BLOCKS * f.BLOCK]), \
                        self.assertRaisesRegex(ValueError, "sparse"):
                    f._copy_sparse(stream.fileno(), stream)


if __name__ == "__main__":
    unittest.main()
