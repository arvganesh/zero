"""Offline tests for the reader's front-light preference record."""
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import journal, light_profile as light, persistence

OFF = 0x5a400000
WARM = OFF | 20 | (23 << 5) | (4 << 10) | (19 << 15)


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / light.NAME

    def reject(self, directory):
        with self.assertRaises((ValueError, OSError)):
            light.load(directory)
        with self.assertRaises((ValueError, OSError)):
            light.save(directory, WARM)

    def test_exact_fields(self):
        self.assertEqual(light.DEFAULT, OFF | 24 | (8 << 10) | (12 << 15))
        for shift in (0, 5, 10, 15):
            for level in range(32):
                self.assertEqual(light.valid(OFF | (level << shift)), level <= 24)
        for invalid in (None, True, float(OFF), str(OFF), 0, -1, OFF | 1 << 32,
                        OFF ^ (1 << 20), OFF ^ (1 << 31), OFF | 25, OFF | 31 << 15):
            self.assertFalse(light.valid(invalid))
            with self.assertRaises(ValueError):
                light.save(self.root, invalid)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_defaults_disabled_and_idempotent(self):
        with patch.object(os, "open", side_effect=AssertionError):
            self.assertEqual(light.load(None), light.DEFAULT)
            light.save(None, WARM)
        self.assertEqual(light.load(self.root), light.DEFAULT)
        self.assertFalse(self.path.exists())
        for word in (light.DEFAULT, WARM, OFF, light.DEFAULT):
            light.save(self.root, word)
            self.assertEqual(light.load(self.root), word)
            first = self.path.stat()
            self.assertEqual(stat.S_IMODE(first.st_mode), 0o600)
            self.assertEqual(first.st_nlink, 1)
            head = b"ZEROLIT1" + struct.pack("<I", word)
            self.assertEqual(self.path.read_bytes(), head + struct.pack("<I", zlib.crc32(head)))
            with patch.object(os, "pwrite", side_effect=AssertionError):
                light.save(self.root, word)
            self.assertEqual(self.path.stat().st_ino, first.st_ino)
            self.assertEqual(self.path.stat().st_mtime_ns, first.st_mtime_ns)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_existing_journal_and_sqlite_profiles(self):
        with journal.profile(self.root):
            sentinel = self.root / "journal.nvm"
            sentinel.write_bytes(b"untouched")
            light.save(self.root, OFF)
            self.assertEqual(sentinel.read_bytes(), b"untouched")
        self.root.chmod(0o755)
        with persistence.profile(self.root) as session:
            session.put("other", [1, 2])
            light.save(self.root, WARM)
            self.assertEqual(session.get("other", []), [1, 2])
            self.assertEqual(light.load(self.root), WARM)

    def test_malformed_records_remain_untouched(self):
        raw = light._encode(WARM)
        for data in (b"", raw[:-1], raw + b"x", b"x" + raw[1:],
                     raw[:-1] + bytes([raw[-1] ^ 1]), light._encode(OFF | 31), bytes(4096)):
            self.path.write_bytes(data)
            self.path.chmod(0o600)
            self.reject(self.root)
            self.assertEqual(self.path.read_bytes(), data)
        self.path.write_bytes(raw)
        for mode in (0o400, 0o644, 0o660):
            self.path.chmod(mode)
            self.reject(self.root)
        self.path.chmod(0o600)

    def test_directory_and_link_checks(self):
        folder = self.root / "folder"
        alias = self.root / "alias"
        alias.symlink_to(folder, target_is_directory=True)
        self.reject(folder)
        self.assertFalse(folder.exists())
        folder.mkdir(mode=0o700)
        (folder / "inside").mkdir(mode=0o700)
        for bad in (alias, alias / "inside", folder / "..", "/dev/null", "/Volumes/external",
                    "/private/var/automount/remote", "//server/folder", "file:///tmp/test"):
            self.reject(bad)
        folder.chmod(0o777)
        self.reject(folder)
        target = self.root / "other"
        target.write_bytes(light._encode(OFF))
        target.chmod(0o600)
        self.path.symlink_to(target)
        self.reject(self.root)
        self.assertTrue(self.path.is_symlink())
        self.path.unlink()
        os.link(target, self.path)
        self.reject(self.root)
        self.assertEqual(light._encode(OFF), target.read_bytes())
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        self.reject(self.root)
        self.path.unlink()
        self.path.mkdir()
        self.reject(self.root)

    def test_failed_writes_and_readback(self):
        with patch.object(os, "link", side_effect=OSError):
            with self.assertRaises(OSError):
                light.save(self.root, WARM)
        self.assertEqual(list(self.root.iterdir()), [])
        light.save(self.root, OFF)
        for failure in (patch.object(os, "pwrite", return_value=4),
                        patch.object(journal, "_sync", side_effect=OSError),
                        patch.object(os, "pread", side_effect=[light._encode(OFF), bytes(16)]),
                        patch.object(os, "replace", side_effect=OSError)):
            with failure, self.assertRaises(OSError):
                light.save(self.root, WARM)
            self.assertEqual(list(self.root.iterdir()), [self.path])
            self.assertEqual(light.load(self.root), OFF)

    def test_replaced_destination_before_publication(self):
        light.save(self.root, OFF)

        def replace(_):
            self.path.rename(self.root / "previous")
            self.path.write_bytes(b"unrelated")

        with patch.object(journal, "_sync", side_effect=replace), self.assertRaises(ValueError):
            light.save(self.root, WARM)
        self.assertEqual(self.path.read_bytes(), b"unrelated")
        self.assertEqual((self.root / "previous").read_bytes(), light._encode(OFF))
        self.assertEqual(len(list(self.root.iterdir())), 2)

    @unittest.skipUnless(sys.platform == "darwin", "macOS temporary directory aliases")
    def test_system_temporary_aliases(self):
        host_tmp = str(Path(tempfile.gettempdir()).resolve()).removeprefix("/private")
        for alias in ("/tmp", host_tmp):
            with tempfile.TemporaryDirectory(dir=alias) as tmp:
                light.save(tmp, WARM)
                self.assertEqual(light.load(Path(tmp).resolve()), WARM)


if __name__ == "__main__":
    unittest.main()
