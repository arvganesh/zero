"""Compare only synthetic PW7 head, p1, p2 and tail files in private temp directories."""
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

from qemu import storage_fixture
from . import compare_backup as cb, user_area as area


HEAD, P1, P2, TAIL = PIECES = (*area.REGIONS[:3], area.REGIONS[-1])


class CompactReadback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.before = Path(tmp.name) / "private-first"
        self.after = Path(tmp.name) / "private-second"
        for folder in (self.before, self.after):
            folder.mkdir(mode=0o700)
            self.write(folder)

    @staticmethod
    def write(folder, *, metadata=None, changes=()):
        rows = []
        for part in PIECES:
            path = folder / part.name
            with path.open("wb") as image:
                os.fchmod(image.fileno(), 0o600)
                image.truncate(part.size)
                for pos, data in (metadata or storage_fixture.make_metadata()).items():
                    if part.start <= pos < part.end:
                        image.seek(pos - part.start)
                        image.write(data)
                for pos in changes:
                    if part.start <= pos < part.end:
                        image.seek(pos - part.start)
                        image.write(b"X")
            with path.open("rb") as image:
                rows.append(hashlib.file_digest(image, "sha256").hexdigest() + "  " + part.name + "\n")
        catalog = folder / "SHA256SUMS"
        catalog.write_text("".join(reversed(rows)))
        catalog.chmod(0o600)

    def check(self, expected, other=None):
        report = cb.compare_compact(self.before, self.after if other is None else other)
        self.assertEqual(report["comparison"], expected)
        self.assertEqual(report["scope"], "head-p1-p2-tail")
        self.assertFalse(report["complete_user_area"])
        self.assertFalse(report["hardware_ready"])
        self.assertEqual(report["origin"], "unverified")
        self.assertEqual(report["recovery"], "unverified")
        self.assertNotRegex(json.dumps(report), r"mmcblk0|private-first|private-second|/|[0-9a-f]{64}")
        if expected == "unverified":
            self.assertEqual(report["compared_bytes"], 0)
            self.assertIsNone(report["different_regions"])
        else:
            self.assertEqual(report["compared_bytes"], 23_085_568)
            self.assertEqual((report["before_format"], report["readback_format"]), ("regions", "regions"))
            self.assertEqual(report["gpt"], "both checked")
            self.assertEqual(report["receipts"], "both matched")
            self.assertTrue(report["known_fixture_detected"])
        return report["different_regions"]

    def test_exact_scope_never_counts_as_complete(self):
        original = {p: p.stat().st_mtime_ns for p in self.before.parent.glob("*/*")}
        self.assertEqual(self.check("matched"), [])
        self.assertEqual(cb.compare(self.before, self.after)["comparison"], "unverified")
        self.assertEqual(original, {p: p.stat().st_mtime_ns for p in self.before.parent.glob("*/*")})

    def test_matched_can_still_be_erased(self):
        warnings = ["generated test disk identifier", "p1 contains only 00 bytes", "p2 contains only 00 bytes"]
        result = cb.compare_compact(self.before, self.after)
        self.assertEqual(result["comparison"], "matched")
        self.assertEqual(result["content_warnings"], dict(before=warnings, readback=warnings))
        self.write(self.after, changes=(P2.start,))
        result = cb.compare_compact(self.before, self.after)
        self.assertEqual(result["content_warnings"], dict(before=warnings, readback=warnings[:-1]))

    def test_full_partition_bytes_and_gpt_mirrors(self):
        # Include the final byte outside the shorter reference kernel image.
        self.write(self.after, changes=(HEAD.end-1, P1.start, P1.end-1, P2.start, P2.end-1))
        self.assertEqual(self.check("different"), ["head", "p1 kernel", "p2 wfm"])
        # Valid but different type GUID and recalculated CRCs on both tables.
        self.write(self.after, metadata=storage_fixture.mutated_entries(0, b"X"))
        self.assertEqual(self.check("different"), ["head", "tail"])

    def test_stale_last_receipt_discards_differences(self):
        self.write(self.after, changes=(P1.end-1,))
        self.assertEqual(self.check("different"), ["p1 kernel"])
        for folder in (self.before, self.after):
            path = folder / "SHA256SUMS"
            saved = path.read_text()
            self.assertTrue(saved.splitlines()[0].endswith(TAIL.name))
            path.write_text(("a" if saved[0] != "a" else "b") + saved[1:])
            self.check("unverified")
            path.write_text(saved)

    def test_bad_gpt_with_good_receipts_on_either_side(self):
        for folder in (self.before, self.after):
            for pos in (storage_fixture.PRIMARY, storage_fixture.MIRROR):
                self.write(folder, changes=(pos,))
                with patch.object(cb, "_stream", side_effect=AssertionError):
                    self.check("unverified")
                self.write(folder)

    def test_requires_exact_four_entries_and_sizes(self):
        catalog = self.after / "SHA256SUMS"
        original = catalog.read_text()
        for bad in (original + "0"*64 + "  mmcblk0p3.img\n", original + original,
                    "a"*64 + "  mmcblk0.img\n", "a"*64 + "  mmcblk0.img.000\n",
                    *(original.replace(row, "") for row in original.splitlines(True))):
            catalog.write_text(bad)
            self.check("unverified")
        catalog.write_text(original)
        with (self.after / P1.name).open("r+b") as image:
            image.truncate(P1.size-1)
        self.check("unverified")

    def test_extra_entry_on_either_side_invalidates_the_export(self):
        for folder in (self.before, self.after):
            with self.subTest(side=folder.name), patch.object(cb, "_stream", side_effect=AssertionError):
                stale = folder / "mmcblk0p3.img"
                stale.touch(mode=0o600)
                self.check("unverified")
                stale.unlink()
                link = folder / "duplicate"
                link.symlink_to(P1.name)
                self.check("unverified")
                link.unlink()
        self.check("matched")

    def test_late_addition_discards_even_validated_differences(self):
        self.write(self.after, changes=(P1.end-1,))
        self.assertEqual(self.check("different"), ["p1 kernel"])
        stream = cb._stream
        for folder in (self.before, self.after):
            extra = folder / ".unfinished"

            def add_after_read(*args):
                yield from stream(*args)
                extra.touch(mode=0o600)

            with self.subTest(side=folder.name), patch.object(cb, "_stream", add_after_read):
                self.check("unverified")
                self.assertTrue(extra.is_file())
                extra.unlink()

    def test_alias_privacy_and_late_change(self):
        self.check("unverified", self.before)
        self.after.chmod(0o755)
        self.check("unverified")
        self.after.chmod(0o700)
        stream = cb._stream

        def replace(*args):
            yield from stream(*args)
            old = self.before / P2.name
            if old.exists():
                old.rename(self.before / "changed")

        with patch.object(cb, "_stream", replace):
            self.check("unverified")
        path = self.after / P1.name
        (self.before / "changed").rename(self.before / P2.name)
        path.unlink()
        os.link(self.before / P1.name, path)
        self.check("unverified")

    def test_cli_needs_explicit_opt_in(self):
        def run(code, *extra):
            args = ["compare_backup", "--before", str(self.before), "--readback", str(self.after), *extra]
            with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cb.main(), code)
            self.assertNotRegex(output.getvalue(), r"private-first|private-second|/|[0-9a-f]{64}")
            return json.loads(output.getvalue())

        self.assertEqual(run(1)["comparison"], "unverified")
        self.assertEqual(run(0, "--compact")["scope"], "head-p1-p2-tail")
        self.write(self.after, changes=(P1.end-1,))
        self.assertEqual(run(2, "--compact")["different_regions"], ["p1 kernel"])
        (self.before / "SHA256SUMS").unlink()
        self.assertEqual(run(1, "--compact")["compared_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
