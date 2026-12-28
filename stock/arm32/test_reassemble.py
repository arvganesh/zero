"""Private temporary synthetic bundles only. No firmware or device required."""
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

from qemu import reassembly_trial as trial
from . import reassemble as tool, user_area as area


class Rebuild(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source, self.dest = root / "private-in", root / "private-out"
        for folder in self.source, self.dest:
            folder.mkdir(mode=0o700)
        self.output = self.dest / tool.NAME
        self.data = bytes(range(71)) + bytes(129) + bytes(range(93)) + bytes(115)
        size = len(self.data)
        regions = tuple(area.Piece(i * 34, (i + 1) * 34, p.name) for i, p in enumerate(area.REGIONS))
        formats = dict(regions=regions, whole=(area.Piece(0, size, area.WHOLE),),
                       split=tuple(area.Piece(i, min(i+103, size), f"chunk.{i}")
                                   for i in range(0, size, 103)))
        self.enterContext(patch.multiple(area, FORMATS=formats, TOTAL=size, PARTS=(),
                                         REGIONS=regions, MAX_READ=23))
        self.table = self.enterContext(patch.object(area, "_table", return_value={"known_fixture_id": True}))

    def bundle(self, kind="split", packed=False):
        rows = []
        for piece in area.FORMATS[kind]:
            block = self.data[piece.start:piece.end]
            path = self.source / (piece.name + (".gz" if packed else ""))
            path.write_bytes(gzip.compress(block) if packed else block)
            path.chmod(0o600)
            rows.append(f"{hashlib.sha256(block).hexdigest()}  {piece.name}\n")
        self.receipt = self.source / "SHA256SUMS"
        self.receipt.write_text("".join(reversed(rows)))
        self.receipt.chmod(0o600)
        return path

    def check(self, status="unverified", verify=False, *, dest=None):
        result = tool.rebuild(self.source, dest or self.dest, verify_only=verify)
        self.assertEqual(result["status"], status)
        self.assertEqual(result["verified_bytes"], 0 if status == "unverified" else len(self.data))
        self.assertEqual(result["verified_backup_bytes"], 0)
        self.assertFalse(result["hardware_ready"])
        self.assertFalse(result["independent_readback_verified"])
        self.assertNotRegex(json.dumps(result), r"private-|[0-9a-f]{64}|/|mmcblk")
        return result

    def test_layouts_sparse_middle_and_end(self):
        for kind, compressed in (("regions", False), ("whole", False), ("split", False), ("split", True)):
            with self.subTest(kind=kind, compressed=compressed):
                self.bundle(kind, compressed)
                verdict = self.check("review")
                self.assertEqual(verdict["source_format"], "split-gzip" if compressed else kind)
                self.assertEqual(verdict["pieces_rechecked"], len(area.FORMATS[kind]))
                self.assertIn("generated test disk identifier", verdict["content_warnings"])
                self.assertEqual(self.output.read_bytes(), self.data)
                self.assertEqual(self.output.stat().st_mode & 0o777, 0o400)
                self.assertEqual(list(self.dest.iterdir()), [self.output])
                self.dest.chmod(0o500)
                self.check("review", True)
                self.dest.chmod(0o700)
                self.output.unlink()
                for path in self.source.iterdir():
                    path.unlink()

    def test_stale_zero_and_changed_original_in_verify_only(self):
        last = self.bundle()
        self.check("review")
        self.output.chmod(0o600)
        stale = self.data[:-1] + b"!"
        self.output.write_bytes(stale)
        self.check(verify=True)
        self.assertEqual(self.output.read_bytes(), stale)
        self.output.write_bytes(self.data)
        last.write_bytes(bytes([1]) * last.stat().st_size)
        self.check(verify=True)
        self.assertEqual(self.output.read_bytes(), self.data)

    def test_missing_receipt_or_bad_last_hash_or_bad_gzip(self):
        last = self.bundle(packed=True)
        rows = self.receipt.read_bytes()
        self.receipt.write_bytes(rows.split(b"\n", 1)[1])
        self.check()
        self.receipt.write_bytes(b"0" * 64 + rows[64:])
        self.check()
        self.receipt.write_bytes(rows)
        last.write_bytes(last.read_bytes()[:-1])
        self.check()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_changed_input_after_output_readback(self):
        self.bundle()
        verify = tool._verify

        def changed(*args):
            verify(*args)
            self.receipt.chmod(0o644)

        with patch.object(tool, "_verify", changed):
            self.check()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_change_during_verify_only_or_publication(self):
        self.bundle()
        link = os.link

        def change():
            self.output.chmod(0o600)
            self.output.write_bytes(bytes(len(self.data)))

        def publish(*args, **kwargs):
            link(*args, **kwargs)
            change()

        with patch.object(os, "link", publish):
            self.check()
        self.output.write_bytes(self.data)
        verify = tool._verify

        def late(*args):
            verify(*args)
            change()

        with patch.object(tool, "_verify", late):
            self.check(verify=True)

    def test_corrupt_writes_and_changed_table(self):
        self.bundle()
        write = tool.pack_split._write
        with patch.object(tool.pack_split, "_write", lambda f, b: write(f, bytes(len(b)))):
            self.check()
        self.table.side_effect = [{"known_fixture_id": True}, {"known_fixture_id": False}]
        self.check()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_no_overwrite_even_on_late_collision(self):
        self.bundle()
        link = os.link

        def collide(*args, **kwargs):
            self.output.write_bytes(b"keep")
            return link(*args, **kwargs)

        with patch.object(os, "link", collide):
            self.check()
        self.check()
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.assertEqual(list(self.dest.iterdir()), [self.output])

    def test_disallow_aliases_devices_and_unsafe_directories(self):
        self.bundle()
        child = self.source / "child"
        child.mkdir(mode=0o700)
        alias = self.dest.parent / "alias"
        alias.symlink_to(self.dest)
        for folder in (child, self.source, Path("/dev/null"), alias):
            self.check(dest=folder)
        self.dest.chmod(0o755)
        self.check()
        self.dest.chmod(0o700)
        self.output.symlink_to(self.receipt)
        self.check()
        self.check(verify=True)
        self.assertTrue(self.output.is_symlink())
        self.output.unlink()
        self.check("review")
        os.link(self.output, self.dest.parent / "alias-file")
        self.check(verify=True)

    def test_write_failure_never_publishes(self):
        self.bundle()
        for fn in ("fsync", "fstatvfs", "link"):
            with patch.object(os, fn, side_effect=OSError("private-detail")):
                self.check()
            self.assertEqual(list(self.dest.iterdir()), [])

    def test_cli_modes(self):
        self.bundle("whole")
        args = ["reassemble", "--source", str(self.source), "--into", str(self.dest)]
        for extra, code in (([], 2), ([], 1), (["--verify-only"], 2)):
            with patch.object(sys, "argv", args + extra), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(tool.main(), code)
            self.assertNotIn("private-", out.getvalue())
        with (patch.object(sys, "argv", args + [str(self.source)]),
              contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit)):
            tool.main()
        self.assertNotIn("private-", err.getvalue())


@unittest.skipUnless(os.getenv("ZERO_FULL_BACKUP_TEST") == "1", "full-size generated files")
class Full(unittest.TestCase):
    def test_original_layouts(self):
        marks = trial._fixture()
        for kind in ("whole", "regions", "split"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                trial._check_sparse(root)
                src, dst = root / "in", root / "out"
                for d in (src, dst):
                    d.mkdir(mode=0o700)
                trial._inputs(src, kind, marks)
                result = tool.rebuild(src, dst)
                self.assertEqual(result["status"], "review")
                self.assertEqual(result["verified_bytes"], trial.SIZE)
                self.assertEqual(result["pieces_rechecked"], len(area.FORMATS[kind]))
                self.assertTrue(result["known_fixture_detected"])
                with (dst / tool.NAME).open("rb") as stream:
                    for offset, data in marks:
                        stream.seek(offset)
                        self.assertEqual(stream.read(len(data)), data)


if __name__ == "__main__":
    unittest.main()
