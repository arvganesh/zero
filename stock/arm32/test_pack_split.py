"""Small generated sources exercise packing, interruption and compressed comparisons."""
import contextlib
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import compare_backup, pack_split as packed, user_area as area


class Pack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root / "private-source"
        self.dest = root / "private-destination"
        self.source.mkdir(mode=0o700)
        self.dest.mkdir(mode=0o700)
        self.parts = tuple(area.Piece(i*109, (i+1)*109, p.name) for i, p in enumerate(area.SPLIT[:3]))
        size = self.parts[-1].end
        regions = tuple(area.Piece(size*i//12, size*(i+1)//12, p.name) for i, p in enumerate(area.REGIONS))
        for setting in (patch.multiple(area, FORMATS={"split": self.parts}, TOTAL=size,
                                      PARTS=(), REGIONS=regions, MAX_READ=57),
                        patch.object(area, "_table", return_value={"known_fixture_id": True})):
            setting.start()
            self.addCleanup(setting.stop)
        rows = []
        for i, p in enumerate(self.parts):
            data = bytes(range(i, i + p.size))
            self.write(self.source / p.name, data)
            rows.append(hashlib.sha256(data).hexdigest() + "  " + p.name + "\n")
        self.original = "".join(reversed(rows)).encode()
        self.catalog = self.source / "SHA256SUMS"
        self.write(self.catalog, self.original)

    @staticmethod
    def write(path, data):
        path.write_bytes(data)
        path.chmod(0o600)

    def part(self, i):
        return self.dest / (self.parts[i].name + ".gz")

    def run_pack(self, status, index=None):
        report = packed.pack(self.source, self.dest, index)
        self.assertEqual(report["status"], status, report)
        self.assertFalse(report["hardware_ready"] or report["source_verified"])
        self.assertEqual(report["recovery"], "unverified")
        self.assertNotRegex(json.dumps(report), r"private-|[a-f0-9]{64}|mmcblk0|/")
        self.assertEqual(report["verified_bytes"], area.TOTAL if status == "review" else 0)
        self.assertFalse(any(f.name.startswith(".packing-") for f in self.dest.iterdir()))
        return report

    def test_reverse_order_resume_and_plain_comparison(self):
        self.run_pack("partial", 2)
        self.assertEqual(area.audit(self.dest)["verified_bytes"], 0)
        first = self.part(2).stat()
        self.assertEqual(self.run_pack("partial", 2)["new_pieces"], 0)
        self.assertEqual(self.run_pack("review")["new_pieces"], 2)
        self.assertEqual(self.part(2).stat().st_ino, first.st_ino)
        self.assertEqual((self.dest / "SHA256SUMS").read_bytes(), self.original)
        for i, p in enumerate(self.parts):
            self.assertEqual(gzip.decompress(self.part(i).read_bytes()), (self.source / p.name).read_bytes())
            self.assertEqual(self.part(i).stat().st_mode & 0o777, 0o600)
        result = compare_backup.compare(self.source, self.dest)
        self.assertEqual(result["comparison"], "matched")
        self.assertEqual(result["readback_format"], "split-gzip")
        self.assertEqual(result["compared_bytes"], area.TOTAL)
        self.assertTrue(result["known_fixture_detected"])
        self.assertEqual(self.run_pack("review")["new_pieces"], 0)

    def test_one_at_a_time_and_changed_catalog(self):
        self.run_pack("partial", 0)
        (self.source / self.parts[0].name).unlink()
        self.catalog.write_bytes(self.original.replace(b"  ", b"   ", 1))
        self.run_pack("unverified", 1)
        self.catalog.write_bytes(b"0"*64 + self.original[64:])
        self.run_pack("unverified", 1)
        self.assertFalse(self.part(1).exists())
        self.catalog.write_bytes(self.original)
        self.run_pack("partial", 1)
        (self.source / self.parts[1].name).unlink()
        self.run_pack("review", 2)

    def test_reject_stale_source_and_unsafe_inputs(self):
        for index in (-1, len(self.parts), False):
            self.run_pack("unverified", index)
        self.catalog.write_bytes(self.original.split(b"\n", 1)[1])
        self.run_pack("unverified")
        self.catalog.write_bytes(self.original)
        self.dest.chmod(0o755)
        self.run_pack("unverified")
        self.dest.chmod(0o700)
        raw = self.source / self.parts[0].name
        raw.write_bytes(b"!"*self.parts[0].size)
        self.run_pack("unverified")
        self.assertFalse(self.part(0).exists())
        self.assertEqual(packed.pack(self.source, self.source)["status"], "unverified")

    def test_corruption_at_end_invalidates_entire_archive(self):
        self.run_pack("review")
        last = self.part(2)
        original = last.read_bytes()
        for bad in (original[:-1], original + b"\0", original + original,
                    gzip.compress(b"x" * self.parts[2].size), original[:-8] + bytes(8)):
            last.write_bytes(bad)
            self.assertEqual(area.audit(self.dest)["verified_bytes"], 0)
            self.assertEqual(compare_backup.compare(self.source, self.dest)["comparison"], "unverified")
            self.run_pack("unverified", 2)
            self.assertEqual(last.read_bytes(), bad)
        last.write_bytes(original)
        self.run_pack("review")

    def test_changes_after_final_audit_discard_all_credit(self):
        audit = area.audit
        self.run_pack("partial", 0)
        self.run_pack("partial", 1)
        piece = self.part(0)
        original = piece.read_bytes()
        extra = self.dest / "extra"

        def changed(folder):
            result = audit(folder)
            self.assertTrue(result["complete"])
            if change == "missing":
                piece.unlink()
            elif change == "replacement":
                self.write(extra, original)
                extra.replace(piece)
            elif change == "rewritten":
                piece.write_bytes(original[:-1] + b"!")
                os.utime(piece, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            else:
                self.write(extra, b"unexpected")
            return result

        for change in ("missing", "replacement", "rewritten", "extra"):
            stamp = piece.stat()
            with self.subTest(change=change), patch.object(area, "audit", changed):
                report = self.run_pack("unverified", 2)
                self.assertFalse(report["complete"])
                self.assertNotIn("content_warnings", report)
            extra.unlink(missing_ok=True)
            self.write(piece, original)
        self.assertEqual(self.run_pack("review", 2)["new_pieces"], 0)

    def test_catalog_check_cannot_outlive_piece_checks(self):
        check = packed._check_catalog

        def change_on_return(path, expected):
            check(path, expected)
            if path == self.dest / "SHA256SUMS" and self.part(1).exists():
                self.part(0).chmod(0o644)

        self.run_pack("partial", 0)
        with patch.object(packed, "_check_catalog", change_on_return):
            self.run_pack("unverified", 1)
        self.part(0).chmod(0o600)
        self.assertEqual(self.run_pack("partial", 1)["new_pieces"], 0)

    def test_no_mixed_or_extra_names_or_links(self):
        self.run_pack("review")
        for name in ("unexpected", self.parts[1].name):
            extra = self.dest / name
            self.write(extra, b"x")
            self.assertEqual(area.audit(self.dest)["verified_bytes"], 0)
            self.run_pack("unverified")
            extra.unlink()
        moved = self.source / "elsewhere"
        self.part(0).rename(moved)
        self.part(0).symlink_to(moved)
        self.run_pack("unverified")
        self.assertEqual(area.audit(self.dest)["verified_bytes"], 0)

    def test_low_space_bad_readback_and_name_collision(self):
        self.run_pack("partial", 0)
        with patch.object(os, "fstatvfs", return_value=SimpleNamespace(f_frsize=4096, f_bavail=1, f_flag=0)):
            self.run_pack("unverified", 1)
        with patch.object(packed, "_check_piece", side_effect=ValueError):
            self.run_pack("unverified", 1)
        self.assertFalse(self.part(1).exists())
        link = os.link

        def collision(*args, **kwargs):
            self.write(self.part(1), b"do not overwrite")
            return link(*args, **kwargs)

        with patch.object(os, "link", collision):
            self.run_pack("unverified", 1)
        self.assertEqual(self.part(1).read_bytes(), b"do not overwrite")

    def test_cli_rejects_bad_arguments_privately(self):
        with patch.object(sys, "argv", ["pack_split", "--piece", "private-value"]), \
                contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
            packed.main()
        self.assertEqual(stop.exception.code, 1)
        self.assertNotIn("private-value", err.getvalue())

    def test_cli_marks_partial_and_review(self):
        args = ["pack_split", "--source", str(self.source), "--into", str(self.dest)]
        for extra, code in ((["--piece", "0"], 3), ([], 2)):
            with patch.object(sys, "argv", args + extra), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(packed.main(), code)
            self.assertNotIn("private-", out.getvalue())


if __name__ == "__main__":
    unittest.main()
