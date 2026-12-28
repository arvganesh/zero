"""Compare synthetic backup images against independent receipt fixtures."""
import contextlib
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from qemu import reassembly_trial
from . import compare_backup as backup, receipt_check, user_area as area


class ReceiptCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.before = self.root / "private-backup"
        self.after = self.root / "private-readback"
        for folder in self.before, self.after:
            folder.mkdir(mode=0o700)
        self.catalog = self.after / "SHA256SUMS"

    @staticmethod
    def _write(path, data):
        path.write_bytes(data)
        path.chmod(0o600)

    def _bundle(self, folder, kind, data):
        rows = []
        for piece in area.FORMATS[kind]:
            chunk = data[piece.start:piece.end]
            if folder == self.before:
                self._write(folder / piece.name, chunk)
            rows.append(hashlib.sha256(chunk).hexdigest() + "  " + piece.name + "\n")
        self._write(folder / "SHA256SUMS", "".join(reversed(rows)).encode("ascii"))

    def _small(self, first="split", second="regions"):
        # Use different, misaligned piece and read boundaries, but real
        # private-file and hashing code. The opt-in test uses full geometry.
        regions = tuple(area.Piece(i * 8, i * 8 + 8, p.name) for i, p in enumerate(area.REGIONS))
        size = regions[-1].end
        formats = dict(regions=regions, whole=(area.Piece(0, size, area.WHOLE),),
                       split=tuple(area.Piece(i, min(i + 13, size), f"chunk.{i}")
                                   for i in range(0, size, 13)))
        for setting in (patch.multiple(area, REGIONS=regions, FORMATS=formats, TOTAL=size, MAX_READ=5),
                        patch.object(area, "_table", return_value={"known_fixture_id": False})):
            setting.start()
            self.addCleanup(setting.stop)
        self.original = bytes(range(size))
        self._bundle(self.before, first, self.original)
        self._bundle(self.after, second, self.original)

    def _check(self, expected, folder=None):
        result = receipt_check.check(self.before, self.after if folder is None else folder)
        self.assertEqual(result["comparison"], expected)
        self.assertEqual(result["scope"], "receipts only")
        for field in ("compared_bytes", "verified_backup_bytes", "readback_verified_bytes"):
            self.assertEqual(result[field], 0)
        self.assertIs(result["hardware_ready"], False)
        self.assertEqual(result["origin"], "unverified")
        self.assertEqual(result["recovery"], "unverified")
        self.assertEqual(result["readback_gpt"], "not checked")
        self.assertNotRegex(json.dumps(result), r"private-|[a-f0-9]{64}|/|mmcblk0|chunk\.|SHA256SUMS")
        if expected == "unverified":
            self.assertEqual(result["before_hashed_bytes"], 0)
            self.assertIsNone(result["different_pieces"])
            self.assertIsNone(result["content_warnings"])
            self.assertIs(result["review_required"], True)
        else:
            self.assertEqual(result["before_hashed_bytes"], area.TOTAL)
            self.assertEqual(result["before_gpt"], "matched")
            self.assertEqual(result["before_receipts"], "matched")
            self.assertIs(result["review_required"], bool(result["content_warnings"] or result["different_pieces"]))
        return result

    @unittest.skipUnless(os.getenv("ZERO_FULL_BACKUP_TEST") == "1",
                         "requires sparse full-size backup and readback hashes")
    def test_full_size(self):
        reassembly_trial._check_sparse(self.root)
        marks = reassembly_trial._fixture()
        reassembly_trial._inputs(self.before, "split", marks)
        rows = [f"{reassembly_trial._reference(marks, p.start, p.end)}  {p.name}\n"
                for p in reversed(area.REGIONS)]
        self._write(self.catalog, "".join(rows).encode("ascii"))
        self.assertLess(sum(p.stat().st_blocks * 512 for p in self.before.iterdir()), 100 << 20)
        result = self._check("matched")
        self.assertIs(result["known_fixture_detected"], True)
        self.assertIn("generated test disk identifier", result["content_warnings"])
        self.assertIs(result["review_required"], True)
        self.assertEqual(result["before_hashed_bytes"], 15_758_000_128)
        self.assertEqual((result["before_format"], result["readback_format"]), ("split", "regions"))
        self.assertEqual(list(self.after.iterdir()), [self.catalog])

    def test_all_layout_pairs_and_difference_granularity(self):
        self._small()
        changed = bytearray(self.original)
        for pos in (0, 15, 16, 79, 80, 95):
            changed[pos] ^= 1
        labels = {"whole": ["whole"], "regions": ["head", "p1 kernel", "p2 wfm", "p9 cache",
                                                   "p10 userdata", "tail"],
                  "split": ["part 000", "part 001", "part 006", "part 007"]}
        for first in area.FORMATS:
            for path in self.before.iterdir():
                path.unlink()
            self._bundle(self.before, first, self.original)
            for second in area.FORMATS:
                with self.subTest(first=first, second=second):
                    self._bundle(self.after, second, self.original)
                    previous = {p: p.stat().st_mtime_ns for p in self.root.glob("*/*")}
                    result = self._check("matched")
                    self.assertEqual(previous, {p: p.stat().st_mtime_ns for p in self.root.glob("*/*")})
                    self.assertEqual((result["before_format"], result["readback_format"]), (first, second))
                    self.assertEqual(result["different_pieces"], [])
                    self._bundle(self.after, second, changed)
                    self.assertEqual(self._check("different")["different_pieces"], labels[second])

    def test_stale_final_original_receipt_discards_all_tentative_results(self):
        self._small()
        self._bundle(self.after, "regions", self.original[::-1])
        self._check("different")
        last = self.before / area.FORMATS["split"][-1].name
        last.write_bytes(last.read_bytes()[:-1] + b"!")
        self._check("unverified")
        last.unlink()
        self._check("unverified")

    def test_compressed_backup_and_plain_receipts(self):
        self._small()
        for piece in area.FORMATS["split"]:
            plain = self.before / piece.name
            compressed = self.before / (piece.name + ".gz")
            self._write(compressed, gzip.compress(plain.read_bytes()))
            plain.unlink()
        result = self._check("matched")
        self.assertEqual((result["before_format"], result["readback_format"]), ("split-gzip", "regions"))
        compressed.write_bytes(compressed.read_bytes()[:-1])
        self._check("unverified")

    def test_both_catalogs_must_be_complete_and_valid(self):
        self._small()
        for path in (self.catalog, self.before / "SHA256SUMS"):
            saved = path.read_bytes()
            for bad in (b"", saved[:-1], saved + saved, saved.split(b"\n", 1)[1],
                        saved + b"a" * 64 + b"  mmcblk0.img\n", b"a" * 4097):
                path.write_bytes(bad)
                self._check("unverified")
            path.write_bytes(saved)
        with patch.object(area, "_table", side_effect=ValueError("private-metadata")):
            self._check("unverified")

    def test_only_separate_private_catalog_allowed(self):
        self._small()
        self._check("unverified", self.before)
        other = self.root / "alias"
        other.symlink_to(self.after)
        self._check("unverified", other)
        self.after.chmod(0o755)
        self._check("unverified")
        self.after.chmod(0o700)
        self.catalog.chmod(0o644)
        self._check("unverified")
        self.catalog.chmod(0o600)
        self._write(self.after / "extra", b"")
        self._check("unverified")
        (self.after / "extra").unlink()
        self.catalog.unlink()
        self.catalog.symlink_to(self.before / "SHA256SUMS")
        self._check("unverified")
        self.catalog.unlink()
        os.link(self.before / "SHA256SUMS", self.catalog)
        self._check("unverified")

    def test_changed_evidence_after_last_block(self):
        self._small()
        original = backup._stream

        def changed(*args):
            yield from original(*args)
            self.catalog.write_bytes(b"")

        with patch.object(backup, "_stream", changed):
            self._check("unverified")

        self._bundle(self.after, "regions", self.original)

        def added(*args):
            yield from original(*args)
            self._write(self.after / "extra", b"")

        with patch.object(backup, "_stream", added):
            self._check("unverified")

    def test_cli(self):
        self._small()
        argv = ["receipt_check", "--before", str(self.before), "--receipts", str(self.after)]

        def invoke(code):
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(receipt_check.main(), code)
            self.assertNotRegex(output.getvalue(), r"private-|[a-f0-9]{64}|/|mmcblk0|chunk\.")
            return json.loads(output.getvalue())["comparison"]

        self.assertEqual(invoke(0), "matched")
        self._bundle(self.after, "regions", self.original[::-1])
        self.assertEqual(invoke(2), "different")
        self.catalog.unlink()
        self.assertEqual(invoke(1), "unverified")
        with patch.object(sys, "argv", argv + ["private-argument"]), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as failure:
                receipt_check.main()
        self.assertEqual(failure.exception.code, 1)
        self.assertNotIn("private-", err.getvalue())


if __name__ == "__main__":
    unittest.main()
