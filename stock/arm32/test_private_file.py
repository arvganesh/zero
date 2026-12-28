"""Synthetic, local-only tests for the private evidence reader."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import private_file


class PrivateFile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.parent = self.root / "private-parent"
        self.parent.mkdir(mode=0o700)
        self.file = self.parent / "private-name"
        self.file.write_bytes(b"private-content")
        self.file.chmod(0o600)

    def rejected(self, path, **options):
        with self.assertRaises(ValueError) as error:
            with private_file.open_checked(path, **options):
                self.fail("An invalid input was accepted")
        message = str(error.exception)
        for token in ("private-parent", "private-name", "private-content", str(self.root)):
            self.assertNotIn(token, message)

    def test_offsets_size_and_lifetime(self):
        self.file.chmod(0o400)
        before = self.file.stat()
        with private_file.open_checked(self.file, exact_size=15, max_size=15) as read_at:
            self.assertEqual(read_at.size, 15)
            self.assertEqual(read_at(8, 7), b"content")
            self.assertEqual(read_at(0, 7), b"private")
            self.assertEqual(read_at(15, 0), b"")
            for offset, length in ((-1, 1), (0, -1), (16, 0), (15, 1), (1, 15),
                                   (1.0, 1), (0, False), (True, 1), (None, 0), (1 << 128, 1)):
                with self.subTest(offset=offset, length=length), self.assertRaises(ValueError):
                    read_at(offset, length)
        with self.assertRaises(ValueError):
            read_at(0, 1)
        after = self.file.stat()
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
        self.assertEqual(before.st_ctime_ns, after.st_ctime_ns)

    def test_size_constraints_before_open(self):
        for options in (dict(max_size=14), dict(exact_size=16), dict(exact_size=15, max_size=14),
                        dict(exact_size=-1), dict(max_size=False), dict(exact_size=15.0)):
            with self.subTest(options=options):
                self.rejected(self.file, **options)
        self.file.write_bytes(b"")
        with private_file.open_checked(self.file, exact_size=0, max_size=0) as read_at:
            self.assertEqual(read_at.size, 0)
            self.assertEqual(read_at(0, 0), b"")

    def test_read_cap_is_per_call(self):
        with self.file.open("r+b") as stream:
            stream.truncate((8 << 20) + 1)
        with private_file.open_checked(self.file) as read_at:
            self.assertEqual(len(read_at(1, 8 << 20)), 8 << 20)
            with patch.object(os, "pread") as pread, self.assertRaises(ValueError):
                read_at(0, (8 << 20) + 1)
            pread.assert_not_called()

    def test_permissions_owner_and_link_count(self):
        self.file.chmod(0o640)
        self.rejected(self.file)
        self.file.chmod(0o600)
        self.parent.chmod(0o750)
        self.rejected(self.file)
        self.parent.chmod(0o700)
        with patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.rejected(self.file)
        os.link(self.file, self.parent / "hard-link")
        self.rejected(self.file)

    def test_missing_nonregular_and_ambiguous_paths(self):
        self.rejected(self.parent / "missing")
        self.rejected(self.parent)
        self.rejected(self.parent / ".." / self.parent.name / self.file.name)
        self.rejected(self.parent / "private-name\x00")
        fifo = self.parent / "fifo"
        os.mkfifo(fifo, 0o600)
        actual_open = os.open
        with patch.object(os, "open", wraps=actual_open) as opened:
            self.rejected(fifo)
            self.assertNotIn("fifo", [call.args[0] for call in opened.call_args_list])
        with patch.object(os, "open") as opened:
            for prefix in ("/dev", "/Network", "/System/Volumes", "/mnt", "//host"):
                self.rejected(Path(prefix) / "private-parent/private-name")
            opened.assert_not_called()

    def test_named_volume_is_permitted_without_volume_discovery(self):
        with patch.object(os, "open") as opened:
            parts = private_file._parts(Path("/Volumes/Example/private/input"))
            self.assertEqual(parts, ("Volumes", "Example", "private", "input"))
            opened.assert_not_called()

    def test_reject_links_to_valid_files_and_directories(self):
        alias = self.parent / "alias"
        alias.symlink_to(self.file)
        self.rejected(alias)
        linked = self.root / "linked"
        linked.symlink_to(self.parent, target_is_directory=True)
        self.rejected(linked / self.file.name)
        ancestor = self.root / "ancestor"
        ancestor.symlink_to(self.root, target_is_directory=True)
        self.rejected(ancestor / self.parent.name / self.file.name)

    @unittest.skipUnless(sys.platform == "darwin", "macOS aliases only")
    def test_mac_temporary_aliases(self):
        for alias in ("/tmp", "/var/folders"):
            with self.subTest(alias=alias):
                with tempfile.TemporaryDirectory(dir="/tmp" if alias == "/tmp" else None) as tmp:
                    target = Path(tmp).resolve() / "input"
                    target.write_bytes(b"sample")
                    target.chmod(0o600)
                    public = Path("/") / target.relative_to("/private")
                    self.assertTrue(public.is_relative_to(alias))
                    with private_file.open_checked(public) as read_at:
                        self.assertEqual(read_at(0, read_at.size), b"sample")

    def test_short_or_failed_read_is_redacted(self):
        with private_file.open_checked(self.file) as read_at:
            with patch.object(os, "pread", return_value=b"short"), self.assertRaises(ValueError):
                read_at(0, 7)
            with patch.object(os, "pread", side_effect=OSError("private-content")):
                with self.assertRaises(ValueError) as error:
                    read_at(0, 7)
                self.assertNotIn("private-content", str(error.exception))

    def test_change_during_read_and_after_final_read(self):
        pread = os.pread

        def mutate(*args):
            data = pread(*args)
            self.file.write_bytes(b"changed-content")
            return data

        with self.assertRaises(ValueError):
            with private_file.open_checked(self.file) as read_at:
                with patch.object(os, "pread", side_effect=mutate), self.assertRaises(ValueError):
                    read_at(0, 7)
        with self.assertRaises(ValueError):
            with private_file.open_checked(self.file) as read_at:
                read_at(0, 7)
                self.file.write_bytes(b"truncated")

    def test_unlinked_file_replacement_and_permission_change(self):
        with self.assertRaises(ValueError):
            with private_file.open_checked(self.file) as read_at:
                replacement = self.parent / "new"
                replacement.write_bytes(self.file.read_bytes())
                replacement.chmod(0o600)
                replacement.replace(self.file)
                with self.assertRaises(ValueError):
                    read_at(0, 1)
        with self.assertRaises(ValueError):
            with private_file.open_checked(self.file):
                self.parent.chmod(0o755)

    def test_replaced_ancestor_even_when_parent_and_file_identical(self):
        with self.assertRaises(ValueError):
            with private_file.open_checked(self.file) as read_at:
                old = self.root.with_name(self.root.name + "-moved")
                self.root.rename(old)
                try:
                    self.root.mkdir(mode=0o700)
                    (old / self.parent.name).rename(self.parent)
                    with self.assertRaises(ValueError):
                        read_at(0, 1)
                finally:
                    old.rmdir()


if __name__ == "__main__":
    unittest.main()
