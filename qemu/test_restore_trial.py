"""Exercise sparse replay boundaries using generated files only."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import restore_trial as trial


class Replay(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "disk"
        self.path.write_bytes(b"a" * 512 + trial.EXPECTED + b"b" * 512)

    def project(self, offset, size, skip=None):
        with self.path.open("rb") as source, tempfile.TemporaryFile(dir=self.path.parent) as out:
            trial._project(source.fileno(), out, offset, size, skip=skip)
            out.seek(0)
            return out.read()

    def test_one_missing_zero_sector_at_nonzero_file_offset(self):
        self.assertEqual(self.project(512, 4096), trial.EXPECTED)
        self.assertEqual(self.project(512, 4096, skip=1024), trial.OLD)
        self.assertEqual(self.project(1024, 512, skip=1024), trial.STALE)
        self.assertEqual(self.project(512, 1024, skip=1024), trial.OLD[:1024])
        self.assertEqual(self.path.read_bytes()[512:-512], trial.EXPECTED)

    def test_bad_extent_and_nonzero_skip_rejected(self):
        for args in ((-1, 512), (0, 0), (0, 5121), (512, 4096, 512), (512, 4096, 513),
                     (512, 4096, 0), (512, 900, 1024)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.project(*args)
        with patch.object(os, "lseek", return_value=0), self.assertRaises(ValueError):
            self.project(512, 4096)

    def test_short_read_never_becomes_zeros(self):
        with patch.object(os, "pread", return_value=b""), self.assertRaises(ValueError):
            self.project(512, 4096)

    @unittest.skipUnless(os.getenv("ZERO_FULL_BACKUP_TEST") == "1", "full generated ext4 rehearsal")
    def test_full(self):
        result = trial.run()
        self.assertEqual(result["simulation"], "passed")
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["stale"]["different_regions"], ["p10 userdata"])
        self.assertTrue(result["swapped"]["boot_pair_reversed"])
        self.assertEqual(result["corrected"]["compared_bytes"], 15_766_388_736)


if __name__ == "__main__":
    unittest.main()
