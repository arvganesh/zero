"""Generated boot pairs and compact user-area catalogs. No private backups."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import restore_check as rc, test_backup_audit, test_compact_compare


class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.left, self.first, self.right, self.second = self.paths = [
            root / ("private-" + str(i)) for i in range(4)]
        for folder in self.paths:
            folder.mkdir(mode=0o700)
        for folder in (self.left, self.right):
            test_compact_compare.CompactReadback.write(folder)
        for folder in (self.first, self.second):
            self.pair(folder, 20, 21)

    @staticmethod
    def pair(folder, a, b):
        test_backup_audit.bundle(folder / "boot0-backup", "boot0", a, catalog=True)
        test_backup_audit.bundle(folder / "boot1-backup", "boot1", b)

    def compare(self, expected, *, compact=True, paths=None):
        result = rc.check(*(paths or self.paths), compact=compact)
        self.assertEqual(rc.exit_code(result), expected)
        self.assertFalse(result["hardware_ready"])
        self.assertFalse(result["independent_readback_verified"])
        self.assertFalse(result["payload_validity_verified"])
        self.assertFalse(result["complete_user_area"])
        self.assertEqual(result["recovery"], "unverified")
        self.assertTrue(result["review_required"])
        self.assertNotRegex(json.dumps(result), r"private-|/|aabbcc|[0-9a-f]{64}|mmcblk")
        if expected == 1:
            for key in ("compared_bytes", "boot_area_bytes", "user_area_bytes"):
                self.assertEqual(result[key], 0)
            for key in ("boot_profiles", "content_warnings", "different_regions", "boot_pair_reversed"):
                self.assertIsNone(result[key])
        else:
            self.assertEqual(result["compared_bytes"], 31_474_176)
            self.assertEqual(result["user_area_bytes"], 23_085_568)
        return result

    def test_partial_is_explicit_and_never_clean(self):
        self.compare(1, compact=False)
        result = self.compare(3)
        self.assertEqual(result["comparison"], "matched")
        self.assertEqual(result["different_regions"], [])
        self.assertIn("p2 contains only 00 bytes", result["content_warnings"]["before"])

    def test_one_pair_and_mixed_modes(self):
        args = ["restore_check", "--inspect-boot", str(self.first)]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rc.main(), 3)
        report = json.loads(out.getvalue())
        self.assertEqual(report["receipts"], "both matched")
        self.assertEqual(report["components"]["bl2"], "different")
        self.assertFalse(report["hardware_ready"])
        self.assertNotRegex(out.getvalue(), r"private-|/|aabbcc|[0-9a-f]{64}")
        with (patch.object(sys, "argv", args + ["--compact"]),
              contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit)):
            rc.main()
        (self.first / "boot0-backup/SHA256SUMS").write_text("stale")
        failed = rc.inspect_boot(self.first)
        self.assertEqual(failed["status"], "unverified")
        self.assertNotIn("components", failed)

    def test_same_wrong_order_in_both_sets(self):
        # Generated references distinguish the two uniform fills at the FIT offset.
        import hashlib
        def ref(value):
            return 32, hashlib.sha256(bytes([value]) * 32).hexdigest()
        with patch.dict(rc.boot_profile.amaro_reference.INPUTS, {"u-boot.bin": ref(21)}), \
                patch.object(rc.boot_profile, "QUICKBOOT", ref(20)):
            result = self.compare(3)
        self.assertFalse(result["boot_pair_reversed"])
        for side in ("before", "readback"):
            self.assertTrue(result["boot_profiles"][side]["boot_pair_reversed"])
            self.assertIn("Boot areas appear reversed", result["content_warnings"][side])

    def test_separate_changes_and_reversal(self):
        self.pair(self.second, 21, 20)
        result = self.compare(2)
        self.assertTrue(result["boot_pair_reversed"])
        self.assertEqual(result["different_regions"], ["boot0", "boot1"])
        self.pair(self.second, 20, 22)
        test_compact_compare.CompactReadback.write(self.right, changes=(test_compact_compare.P2.start,))
        result = self.compare(2)
        self.assertFalse(result["boot_pair_reversed"])
        self.assertEqual(result["different_regions"], ["boot1", "p2 wfm"])

    def test_equal_erased_boot_areas_need_review(self):
        for folder in (self.first, self.second):
            self.pair(folder, 0, 255)
        result = self.compare(3)
        for warnings in result["content_warnings"].values():
            self.assertIn("boot0 contains only 00 bytes", warnings)
            self.assertIn("boot1 contains only ff bytes", warnings)

    def test_do_not_compare_a_set_to_itself_or_accept_a_duplicate(self):
        self.compare(1, paths=(self.left, self.first, self.right, self.first))
        self.compare(1, paths=(self.left, self.first, self.left, self.second))
        self.pair(self.second, 20, 20)
        self.compare(1)

    def test_shared_image_and_missing_status(self):
        target = self.second / "boot0-backup/boot0.img"
        target.unlink()
        os.link(self.first / "boot0-backup/boot0.img", target)
        self.compare(1)
        target.unlink()
        self.pair(self.second, 20, 21)
        (self.second / "boot1-backup/status.boot1.txt").unlink()
        self.compare(1)

    def test_late_failure_in_either_area_discards_every_finding(self):
        self.pair(self.second, 21, 20)
        compare = rc.compare_backup._compare

        def late_change(*args, **kwargs):
            result = compare(*args, **kwargs)
            receipt = self.first / "boot1-backup/mac.boot1.sha256"
            receipt.chmod(0o666)
            return result

        with patch.object(rc.compare_backup, "_compare", late_change):
            self.compare(1)
        (self.first / "boot1-backup/mac.boot1.sha256").chmod(0o600)
        with (self.right / test_compact_compare.P2.name).open("r+b") as stream:
            stream.write(b"!")
        self.compare(1)

    def test_cli_and_argument_errors_omit_paths(self):
        args = ["restore_check", "--before", str(self.left), "--before-boot", str(self.first),
                "--readback", str(self.right), "--readback-boot", str(self.second), "--compact"]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rc.main(), 3)
        self.assertEqual(json.loads(out.getvalue())["comparison"], "matched")
        with (patch.object(sys, "argv", args + [str(self.left)]),
              contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit)):
            rc.main()
        self.assertNotIn("private-", err.getvalue())


if __name__ == "__main__":
    unittest.main()
