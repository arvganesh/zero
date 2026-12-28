"""Tests only create synthetic private temporary bundles."""
import contextlib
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
from . import compare_backup as cb, user_area as area


class Readback(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.first = self.root / "private-first"
        self.second = self.root / "private-second"
        self.first.mkdir(mode=0o700)
        self.second.mkdir(mode=0o700)

    def check(self, expected, second=None):
        result = cb.compare(self.first, self.second if second is None else second)
        self.assertEqual(result["comparison"], expected)
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["recovery"], "unverified")
        self.assertEqual(result["origin"], "unverified")
        self.assertNotRegex(json.dumps(result), r"private-first|private-second|[a-f0-9]{64}|mmcblk0|/")
        if expected == "unverified":
            self.assertIsNone(result["different_regions"])
            self.assertEqual(result["compared_bytes"], 0)
        else:
            self.assertEqual(result["compared_bytes"], area.TOTAL)
        return result

    @unittest.skipUnless(os.getenv("ZERO_FULL_BACKUP_TEST") == "1",
                         "full synthetic comparison requires ZERO_FULL_BACKUP_TEST=1")
    def test_full_size(self):
        reassembly_trial._check_sparse(self.root)
        marks = reassembly_trial._fixture()
        reassembly_trial._inputs(self.first, "split", marks)
        reassembly_trial._inputs(self.second, "regions", marks)
        files = list(self.first.iterdir()) + list(self.second.iterdir())
        self.assertLess(sum(f.stat().st_blocks * 512 for f in files), 100 << 20)
        result = self.check("matched")
        self.assertTrue(result["known_fixture_detected"])
        self.assertEqual(result["different_regions"], [])
        self.assertEqual((result["before_format"], result["readback_format"]), ("split", "regions"))
        self.assertEqual(result["compared_bytes"], 15_758_000_128)
        # Change a byte on each side of the kernel / waveform boundary.
        # Reissue valid synthetic receipts to force a real content comparison.
        catalog = self.second / "SHA256SUMS"
        rows = catalog.read_text().splitlines()
        for part, pos in ((area.PARTS[0], -1), (area.PARTS[1], 0)):
            with (self.second / part.name).open("r+b") as f:
                f.seek(pos % part.size)
                f.write(b"!")
                f.seek(0)
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            rows = [digest + "  " + part.name if row.endswith("  " + part.name) else row for row in rows]
        catalog.write_text("\n".join(rows) + "\n")
        self.assertEqual(self.check("different")["different_regions"], ["p1 kernel", "p2 wfm"])

    def _small(self, before="whole", readback="split"):
        # Only shrink the logical geometry for fast streaming tests. Real
        # private-file checks, catalogs, hashing and comparisons still run.
        regions = tuple(area.Piece(i*8, (i+1)*8, p.name) for i, p in enumerate(area.REGIONS))
        size = regions[-1].end
        formats = {"regions": regions, "whole": (area.Piece(0, size, area.WHOLE),),
                   "split": tuple(area.Piece(i, min(i+13, size), f"chunk.{i}")
                                  for i in range(0, size, 13))}
        for p in (patch.multiple(area, FORMATS=formats, REGIONS=regions, TOTAL=size),
                  patch.object(area, "_table", return_value={"known_fixture_id": False}),
                  patch.object(area, "MAX_READ", 5)):
            p.start()
            self.addCleanup(p.stop)
        self.original = bytes(range(size))
        self._write(self.first, before, self.original)
        self._write(self.second, readback, self.original)

    @staticmethod
    def _write(folder, kind, data):
        rows = []
        for p in area.FORMATS[kind]:
            raw = data[p.start:p.end]
            image = folder / p.name
            image.write_bytes(raw)
            image.chmod(0o600)
            rows.append(hashlib.sha256(raw).hexdigest() + "  " + p.name + "\n")
        catalog = folder / "SHA256SUMS"
        catalog.write_text("".join(reversed(rows)))
        catalog.chmod(0o600)

    def test_unordered_catalog_and_boundary_differences(self):
        self._small()
        baseline = {p: p.stat().st_mtime_ns for p in self.root.glob("*/*")}
        self.assertEqual(self.check("matched")["different_regions"], [])
        self.assertEqual(baseline, {p: p.stat().st_mtime_ns for p in self.root.glob("*/*")})
        raw = bytearray(self.original)
        for pos in (0, 7, 8, 12, 13, 16, 79, 80, 87, 88, 95):
            raw[pos] ^= 1
        self._write(self.second, "split", raw)
        self.assertEqual(self.check("different")["different_regions"],
                         ["head", "p1 kernel", "p2 wfm", "p9 cache", "p10 userdata", "tail"])

    def test_late_digest_failure_disallows_partial_results(self):
        self._small("split", "regions")
        raw = bytes([255]) + self.original[1:]
        self._write(self.second, "regions", raw)
        self.assertEqual(self.check("different")["different_regions"], ["head"])
        for folder, kind in ((self.first, "split"), (self.second, "regions")):
            path = folder / area.FORMATS[kind][-1].name
            original = path.read_bytes()
            path.write_bytes(original[:-1] + b"!")
            self.check("unverified")
            path.write_bytes(original)

    def test_incomplete_catalog_and_truncated_file(self):
        self._small()
        catalog = self.second / "SHA256SUMS"
        saved = catalog.read_text()
        catalog.write_text(saved.split("\n", 1)[1])
        self.check("unverified")
        catalog.write_text(saved)
        (self.second / area.FORMATS["split"][-1].name).write_bytes(b"X")
        self.check("unverified")

    def test_same_folder_alias_and_unsafe_files(self):
        self._small("whole", "whole")
        self.check("matched")
        self.check("unverified", self.first / ".")
        alias = self.root / "pointer"
        alias.symlink_to(self.first)
        self.check("unverified", alias)
        other = self.second / area.WHOLE
        other.chmod(0o644)
        self.check("unverified")
        other.unlink()
        other.symlink_to(self.first / area.WHOLE)
        self.check("unverified")
        other.unlink()
        os.link(self.first / area.WHOLE, other)
        self.check("unverified")

    def test_changes_while_comparing(self):
        self._small()
        stream = cb._stream

        def replace_after_read(*args):
            yield from stream(*args)
            # Even replacement after the last byte must invalidate the result.
            path = self.first / area.WHOLE
            if path.exists():
                path.rename(self.first / "moved")

        with patch.object(cb, "_stream", replace_after_read):
            self.check("unverified")

    def test_gpt_checked_in_both_inputs_before_stream(self):
        # Two sparse files with the exact AO5 geometry. Dummy receipts cannot
        # count as evidence. Stop immediately if validation misses bad GPTs.
        reassembly_trial._check_sparse(self.root)
        for folder in (self.first, self.second):
            path = folder / area.WHOLE
            with path.open("xb") as image:
                image.truncate(area.TOTAL)
                for pos, data in reassembly_trial.storage_fixture.make_metadata().items():
                    image.seek(pos)
                    image.write(data)
            path.chmod(0o600)
            catalog = folder / "SHA256SUMS"
            catalog.write_text("a" * 64 + "  " + area.WHOLE + "\n")
            catalog.chmod(0o600)
        for folder in (self.first, self.second):
            with (folder / area.WHOLE).open("r+b") as image:
                image.seek(-1, 2)
                image.write(b"x")
            with patch.object(cb, "_stream", side_effect=AssertionError):
                self.check("unverified")
            with (folder / area.WHOLE).open("r+b") as image:
                image.seek(-1, 2)
                image.write(b"\0")

    def test_cli_exit_codes_and_redaction(self):
        self._small()

        def run(code):
            args = ["compare_backup", "--before", str(self.first), "--readback", str(self.second)]
            with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cb.main(), code)
            raw = out.getvalue()
            self.assertNotIn(str(self.root), raw)
            self.assertNotRegex(raw, r"[a-f0-9]{64}")
            return json.loads(raw)["comparison"]

        self.assertEqual(run(0), "matched")
        self._write(self.second, "split", self.original[::-1])
        self.assertEqual(run(2), "different")
        (self.second / "SHA256SUMS").unlink()
        self.assertEqual(run(1), "unverified")


if __name__ == "__main__":
    unittest.main()
