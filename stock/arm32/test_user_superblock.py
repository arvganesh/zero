"""Exercise redacted AO5 geometry observations on disposable local files."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from qemu import book_image, storage_fixture
from . import ext_samples, user_area as ua, user_superblock as sb
from .test_user_area import fixture, receipts


def change(header, pos, value, width=4, *, recalc=True):
    raw = bytearray(header)
    raw[pos:pos+width] = value.to_bytes(width, "little")
    if recalc and raw[101] & 4:
        struct.pack_into("<I", raw, 1020, sb._crc32c(raw[:1020]))
    return bytes(raw)


class Headers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs = {name: ext_samples.headers(name) for name in ext_samples._BLOCK}

    def test_independent_copies_and_offsets(self):
        for name, block, addr in (("archive", 4096, 134225920), ("modern", 4096, 134225920),
                                  ("sim", 4096, 134225920), ("1k", 1024, 8397824),
                                  ("2k", 2048, 33562624)):
            primary, spare = self.pairs[name]
            calls = []

            def read(pos, size):
                calls.append((pos, size))
                return {9216: primary, addr: spare}[pos]

            with self.subTest(profile=name):
                info = sb.inspect(read)
                self.assertEqual(calls, [(9216, 1024), (addr, 1024)])
                self.assertEqual(info["status"], "matched", info)
                self.assertEqual(info["secondary"], "matched")
                self.assertEqual(info["block_bytes"], block)
                self.assertEqual(info["archive_settings_match"], name == "archive")
                self.assertEqual(info["demo_geometry_match"], name == "sim")
                self.assertEqual(info["internal_journal"], name != "sim")
                self.assertEqual(info["encryption_capable"], name == "archive")
                self.assertEqual(info["metadata_checksum"], "absent" if name == "sim" else "matched")
                self.assertFalse(info["hardware_ready"] or info["directory_policy_verified"]
                                 or info["boot_compatibility_verified"]
                                 or info["filesystem_consistency_verified"])
                self.assertNotIn(primary[104:120].hex(), json.dumps(info))

    def test_corrupt_or_unsupported_primary_stops_reads(self):
        raw = self.pairs["modern"][0]
        for pos, val, size in ((4, 0, 4), (4, 2984954, 4), (8, 2984954, 4),
                               (12, 0xffffffff, 4), (16, 0xffffffff, 4), (20, 1, 4),
                               (24, 31, 4), (28, 7, 4), (32, 0, 4), (36, 0, 4),
                               (40, 0, 4), (56, 0, 2), (72, 3, 4), (76, 0, 4),
                               (84, 1, 4), (88, 127, 2), (88, 384, 2), (90, 1, 2),
                               (92, 0x204, 4), (96, 0xca, 4), (100, 0x603, 4),
                               (104, 0, 16), (224, 0, 4), (228, 1, 4), (254, 32, 2),
                               (336, 1, 4), (340, 1, 4), (344, 1, 4), (373, 2, 1)):
            with self.subTest(pos=pos, value=val):
                calls = []
                altered = change(raw, pos, val, size)
                result = sb.inspect(lambda off, n: calls.append((off, n)) or altered)
                self.assertIn(result["status"], ("invalid", "unsupported"), result)
                self.assertEqual(calls, [(9216, 1024)])
        for data in (raw[:-1], raw + b"x", b"", None, bytearray(raw), bytes(1024),
                     change(raw, 104, 0, 16, recalc=False), change(raw, 100, 3)):
            self.assertEqual(sb.inspect(lambda *_: data)["status"], "invalid")

    def test_corruption_and_different_snapshots(self):
        raw, second = self.pairs["archive"]
        for bad in (raw, second[:-1], self.pairs["modern"][1],
                    change(second, 104, 1, 16), change(second, 60, 1, 2, recalc=False)):
            result = sb.inspect(lambda pos, _: raw if pos == 9216 else bad)
            self.assertEqual(result["status"], "review")
            self.assertEqual(result["secondary"], "mismatch")
        for pos, val, size in ((58, 0, 2), (58, 3, 2), (96, 0x102c6, 4),
                               (232, 123, 4), (404, 1, 4), (100, 0x1046b, 4),
                               (4, 2984952, 4), (92, 0x8000003c, 4)):
            with self.subTest(pos=pos, val=val):
                modified = change(raw, pos, val, size)
                result = sb.inspect(lambda off, _: modified if off == 9216 else second)
                self.assertEqual(result["status"], "review", result)
                self.assertTrue(result["issues"])
        # Do not disclose user-controlled names or underlying callback messages.
        marker = b"PrivateBookTitle"
        private = change(raw, 120, int.from_bytes(marker, "little"), 16)

        def broken(offset, size):
            if offset != 9216:
                raise OSError(marker.decode())
            return private

        result = sb.inspect(broken)
        self.assertEqual(result["status"], "review")
        self.assertNotIn(marker.decode(), json.dumps(result))


class LocalFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data, self.other = ext_samples.headers("archive")

    def cli(self, path, expected):
        cmd = [sys.executable, "-m", "stock.arm32.user_area", "--store-metadata", path]
        result = subprocess.run(cmd, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stdout)
        self.assertFalse(result.stderr)
        self.assertNotIn(str(path).encode(), result.stdout)
        self.assertNotIn(self.data[104:120].hex().encode(), result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["verified_bytes"], 0)
        self.assertFalse(report["hardware_ready"] or report["complete"] or report["source_verified"])
        return report

    def test_cli_separates_coverage_and_warnings(self):
        with patch.object(sys, "argv", ["user_area", "--bundle", str(self.root)]), \
                patch("builtins.print"):
            for complete, warnings, expected in ((True, ["needs review"], 2), (True, [], 0),
                                                 (False, ["needs review"], 1), (False, [], 1)):
                fake = dict(complete=complete, content_warnings=warnings)
                with patch.object(ua, "audit", return_value=fake):
                    self.assertEqual(ua.main(), expected)

    def test_explicit_private_files(self):
        path = self.root / "private"
        path.write_bytes(self.data)
        path.chmod(0o600)
        self.assertEqual(self.cli(path, 0)["user_store"]["status"], "primary only")
        link = self.root / "link"
        link.symlink_to(path)
        self.cli(link, 1)
        path.chmod(0o644)
        self.cli(path, 1)
        path.chmod(0o600)
        path.write_bytes(self.data + b"x")
        self.cli(path, 1)
        path.write_bytes(bytes(1024))
        self.cli(path, 1)

    def test_partition_and_disk_specific_reads(self):
        for whole in (False, True):
            pieces = ua.FORMATS["whole"] if whole else ua.PARTS[-1:]
            fixture(self.root, pieces)
            path = self.root / pieces[0].name
            base = ua.PARTS[-1].start if whole else 0
            with path.open("r+b") as f:
                for offset, raw in ((9216, self.data), (134225920, self.other)):
                    f.seek(base + offset)
                    f.write(raw)
            before = path.stat()
            with patch.object(os, "pread", wraps=os.pread) as read:
                report = ua.inspect_store(path)
            expected = list(storage_fixture.REGIONS.items()) if whole else []
            expected += [(base + 9216, 1024), (base + 134225920, 1024)]
            self.assertEqual([(c.args[2], c.args[1]) for c in read.call_args_list], expected)
            self.assertEqual(report["user_store"]["status"], "matched")
            self.assertEqual(self.cli(path, 2 if whole else 0), report)
            self.assertEqual(bool(report["content_warnings"]), whole)
            self.assertEqual(before.st_mtime_ns, path.stat().st_mtime_ns)
            with path.open("r+b") as f:
                f.seek(base + 134225920)
                f.write(bytes(1024))
            self.assertEqual(self.cli(path, 2)["user_store"]["secondary"], "mismatch")
            if whole:
                with path.open("r+b") as f:
                    f.write(book_image.MARKER)
                self.cli(path, 1)

    def test_catalog_checks_only_complete_receipted_p10(self):
        for kind, pieces in ua.FORMATS.items():
            with tempfile.TemporaryDirectory() as tmp, self.subTest(kind=kind):
                folder = Path(tmp)
                fixture(folder, pieces)
                receipts(folder, pieces, mock=True)
                for pos, raw in ((9216, self.data), (134225920, self.other)):
                    absolute = ua.PARTS[-1].start + pos
                    piece = next(p for p in pieces if p.start <= absolute < p.end)
                    with (folder / piece.name).open("r+b") as f:
                        f.seek(absolute - piece.start)
                        f.write(raw)
                # The separate full-size stream test exercises every byte.
                with patch.object(ua, "_digest", return_value="a"*64):
                    report = ua.audit(folder)
                    self.assertEqual(report["user_store"]["status"], "matched")
                    self.assertTrue(report["table"]["known_fixture_id"])
                    if kind == "split":
                        receipts(folder, pieces[:-2] + pieces[-1:], mock=True)
                        self.assertEqual(ua.audit(folder)["user_store"], "not checked")
                with patch.object(ua, "_digest", return_value="b"*64):
                    report = ua.audit(folder)
                    self.assertEqual(report["verified_bytes"], 0)
                    self.assertEqual(report["user_store"], "not checked")
                    self.assertEqual(report["critical_content"]["p1"], "missing")


if __name__ == "__main__":
    unittest.main()
