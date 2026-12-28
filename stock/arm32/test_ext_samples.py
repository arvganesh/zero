"""Verify generated superblocks against the AO5 geometry and e2fsprogs."""
import stat
import struct
import unittest
from unittest.mock import patch

from . import ext_samples


class Samples(unittest.TestCase):
    def test_profiles(self):
        run = ext_samples._run

        def checked(folder, tool, *args):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            mode = (folder / "volume").lstat().st_mode
            self.assertTrue(stat.S_ISREG(mode))
            self.assertEqual(stat.S_IMODE(mode), 0o600)
            result = run(folder, tool, *args)
            if tool == "e2fsck":
                self.assertEqual(args, ("-fn", "volume"))
                info = (folder / "volume").stat()
                self.assertEqual(info.st_size, 12_226_371_072)
                self.assertLess(info.st_blocks * 512, 64 << 20)
                header = run(folder, "dumpe2fs", "-h", "volume")
                fields = {k: v.strip() for k, _, v in
                          (line.partition(":") for line in header.splitlines())}
                self.assertEqual(int(fields["Block count"]), count)
                self.assertEqual(int(fields["Block size"]), block)
                self.assertEqual(fields["Filesystem state"], "clean")
                if profile == "archive":
                    self.assertEqual(int(fields["Reserved block count"]), 89600)
                    self.assertEqual(fields["Errors behavior"], "Remount read-only")
                    self.assertIn("encrypt", fields["Filesystem features"].split())
            return result

        for profile, block, count in (("archive", 4096, 2_984_953),
                                      ("modern", 4096, 2_984_953), ("sim", 4096, 2_984_953),
                                      ("1k", 1024, 11_939_815), ("2k", 2048, 5_969_907)):
            with self.subTest(profile=profile), patch.object(ext_samples, "_run", side_effect=checked) as calls:
                data = ext_samples.sample(profile)
                tools = ["mke2fs", "tune2fs", "e2fsck"] if profile == "archive" else ["mke2fs", "e2fsck"]
                self.assertEqual([call.args[1] for call in calls.call_args_list], tools)
                self.assertFalse(calls.call_args.args[0].exists())
                self.assertEqual(len(data), 1024)
                self.assertEqual(data[56:58], b"\x53\xef")
                self.assertEqual(struct.unpack_from("<I", data, 4)[0], count)
                self.assertEqual(1024 << struct.unpack_from("<I", data, 24)[0], block)
                self.assertEqual(struct.unpack_from("<I", data, 20)[0], int(block == 1024))
                self.assertEqual(struct.unpack_from("<H", data, 88)[0], 256)
                masks = (0, 0x42, 3) if profile == "sim" else (4, 0xc2, 0x403)
                if profile == "archive":
                    masks = (0x3c, 0x102c2, 0x46b)
                    self.assertEqual(struct.unpack_from("<I", data, 0)[0], 373888)
                    self.assertEqual(struct.unpack_from("<I", data, 8)[0], 89600)
                    self.assertEqual(struct.unpack_from("<H", data, 60)[0], 2)
                self.assertEqual(struct.unpack_from("<3I", data, 92), masks)
                self.assertEqual(data[373], int(profile != "sim"))

    def test_reject_unknown_before_creating_volume(self):
        with patch.object(ext_samples.tempfile, "TemporaryDirectory") as create:
            for profile in (None, [], "", "4k", "path/to/volume", "sim "):
                with self.subTest(profile=profile), self.assertRaises(ValueError):
                    ext_samples.sample(profile)
            create.assert_not_called()

    def test_cleanup_on_error(self):
        with patch.object(ext_samples, "_run", side_effect=[None, OSError("check failed")]) as calls:
            with self.assertRaisesRegex(OSError, "check failed"):
                ext_samples.sample("modern")
            self.assertFalse(calls.call_args.args[0].exists())


if __name__ == "__main__":
    unittest.main()
