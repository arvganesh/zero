"""Offline backup tests. Sparse local fixtures contain no real PW7 data."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from qemu import storage_fixture
from . import backup_audit, user_area as ua


def fixture(folder, plan):
    metadata = storage_fixture.make_metadata()
    for piece in plan:
        path = folder / piece.name
        with path.open("xb") as image:
            image.truncate(piece.size)
            for offset, data in metadata.items():
                if piece.start <= offset < piece.end:
                    image.seek(offset - piece.start)
                    image.write(data)
        path.chmod(0o600)


def receipts(folder, plan, *, mock=False):
    lines = []
    for item in plan:
        with (folder / item.name).open("rb") as f:
            digest = "a" * 64 if mock else hashlib.file_digest(f, "sha256").hexdigest()
        lines.append(f"{digest}  {item.name}\n")
    path = folder / "SHA256SUMS"
    path.write_text("".join(reversed(lines)))
    path.chmod(0o600)
    return lines


class Backup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def verify(self, status):
        report = ua.audit(self.root)
        self.assertEqual(report["integrity"], status)
        self.assertEqual(report["verified_bytes"] + report["missing_bytes"], ua.TOTAL)
        self.assertFalse(report["hardware_ready"])
        self.assertFalse(report["source_verified"])
        self.assertEqual(report["recovery"], "unverified")
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertNotIn(storage_fixture.DISK.decode(), json.dumps(report))
        return report

    def test_canonical_full_coverage(self):
        self.assertEqual(ua.TOTAL, 15_758_000_128)
        for kind, plan in ua.FORMATS.items():
            description = ua.plan(kind)
            self.assertEqual(description["total_bytes"], ua.TOTAL)
            self.assertEqual([item["name"] for item in description["pieces"]], [i.name for i in plan])
            self.assertEqual(plan[0].start, 0)
            self.assertEqual(plan[-1].end, ua.TOTAL)
            self.assertEqual(len(plan), len({item.name for item in plan}))
            for left, right in zip(plan, plan[1:]):
                self.assertEqual(left.end, right.start)
            self.assertEqual(sum(i.size for i in plan), ua.TOTAL)
        self.assertEqual(len(ua.SPLIT), 15)
        self.assertEqual(ua.SPLIT[-1].size, 725614592)

    def test_real_kernel_waveform_sizes(self):
        plan = ua.PARTS[:2]
        fixture(self.root, plan)
        digests = receipts(self.root, plan)
        before = {p: p.stat().st_mtime_ns for p in self.root.iterdir()}
        report = self.verify("partial")
        self.assertEqual(report["verified_bytes"], 21 << 20)
        self.assertEqual(report["archive_comparison"]["p1_prefix"], "different")
        self.assertEqual(report["archive_comparison"]["p8"], "missing")
        self.assertEqual(report["critical_content"], dict(p1="all-00", p2="all-00", p8="missing"))
        self.assertEqual(len(report["content_warnings"]), 2)
        self.assertFalse(report["payload_validity_verified"])
        self.assertEqual(report["partitions_verified"], [1, 2])
        self.assertEqual(report["gpt"], "not checked")
        self.assertFalse(report["complete"])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.iterdir()})
        self.assertNotIn(digests[0].split()[0], json.dumps(report))
        with (self.root / plan[0].name).open("r+b") as image:
            image.seek(plan[0].size - 1)
            image.write(b"X")
        failed = self.verify("checksum mismatch")
        self.assertEqual(failed["verified_bytes"], 0)
        self.assertNotIn("archive_comparison", failed)

    def test_metadata_only(self):
        plan = ua.FORMATS["whole"]
        fixture(self.root, plan)
        image = self.root / ua.WHOLE
        with patch.object(ua, "_digest", side_effect=AssertionError):
            report = ua.inspect_table(image)
        self.assertFalse(report["complete"])
        self.assertEqual(report["verified_bytes"], 0)
        self.assertEqual(report["gpt"], "matched")
        with image.open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"X")
        with self.assertRaises(ValueError):
            ua.inspect_table(image)

    def test_metadata_and_missing_regions(self):
        plan = [ua.REGIONS[0], ua.PARTS[0], ua.REGIONS[-1]]
        fixture(self.root, plan)
        receipts(self.root, plan)
        result = self.verify("partial")
        self.assertFalse(result["complete"])
        self.assertEqual(result["gpt"], "matched")
        self.assertEqual(result["partitions_verified"], [1])
        self.assertEqual(result["verified_bytes"], (13 << 20) + 2081 * 512)
        with (self.root / plan[-1].name).open("r+b") as stream:
            stream.write(b"X")
        receipts(self.root, plan)
        self.assertEqual(self.verify("invalid")["gpt"], "mismatch")

    def test_emulator_and_wrong_file_size(self):
        plan = [ua.REGIONS[0]]
        fixture(self.root, plan)
        with (self.root / plan[0].name).open("r+b") as stream:
            stream.write(ua.MARKER)
        receipts(self.root, plan)
        self.verify("invalid")
        (self.root / plan[0].name).write_bytes(b"short")
        receipts(self.root, plan)
        self.verify("invalid")

    def test_split_reader_spans_boundaries_and_rejects_gaps(self):
        read = ua._reader([(ua.SPLIT[0], lambda pos, n: b"a" * n),
                           (ua.SPLIT[1], lambda pos, n: b"b" * n),
                           (ua.SPLIT[3], lambda pos, n: b"d" * n)])
        self.assertEqual(read(ua.CHUNK-2, 6), b"aabbbb")
        for pos, size in ((2*ua.CHUNK-1, 2), (-1, 1), (ua.TOTAL, 1), (0, ua.MAX_READ+1)):
            with self.assertRaises(ValueError):
                read(pos, size)

    def test_every_organization_and_gap(self):
        for kind, plan in ua.FORMATS.items():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                fixture(folder, plan)
                receipts(folder, plan, mock=True)
                with patch.object(ua, "_digest", return_value="a"*64) as h:
                    result = ua.audit(folder)
                    self.assertEqual(h.call_count, len(plan))
                self.assertTrue(result["complete"])
                self.assertEqual(result["format"], kind)
                self.assertFalse(result["source_verified"])
                self.assertEqual(result["partitions_verified"], list(range(1, 11)))
                self.assertEqual(result["missing_bytes"], 0)
                if kind == "split":
                    receipts(folder, plan[:7]+plan[8:], mock=True)
                    with patch.object(ua, "_digest", return_value="a"*64):
                        partial = ua.audit(folder)
                    self.assertEqual(partial["missing_bytes"], ua.CHUNK)
                    self.assertEqual(partial["missing_partitions"], [10])

    def test_untrusted_catalog_and_missing_media(self):
        digest = "f" * 64 + "  "
        row = digest + "mmcblk0p1.img\n"
        for malformed in ("", row + row, row.rstrip(), digest + "../mmcblk0p1.img\n",
                          digest + "mmcblk0p11.img\n", row + digest + ua.WHOLE + "\n",
                          digest + ua.WHOLE + ".015\n", row.replace("  ", " *"), row + "\x00"):
            with self.assertRaises(ValueError):
                ua._catalog(malformed.encode())
        self.verify("invalid")
        path = self.root / "SHA256SUMS"
        path.write_text(row)
        path.chmod(0o600)
        self.verify("invalid")
        result = subprocess.run([sys.executable, "-m", "stock.arm32.user_area", "--bundle", self.root],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(result.stderr)
        self.assertNotIn(str(self.root).encode(), result.stdout)
        self.assertEqual(json.loads(result.stdout)["integrity"], "invalid")

    def test_gate_keeps_boot_and_user_area_separate(self):
        fixture(self.root, ua.PARTS[:1])
        receipts(self.root, ua.PARTS[:1])
        report = backup_audit.audit(self.root / "absent", self.root, user_backup=self.root)
        self.assertEqual(report["numbered_partitions_verified"], [1])
        self.assertEqual(report["user_area_verified_bytes"], 13 << 20)
        self.assertFalse(report["user_area"]["complete"])
        self.assertFalse(report["hardware_ready"])
        self.assertNotEqual(report["integrity"], "passed")

    def test_one_generated_header_cannot_count_as_physical_coverage(self):
        for header in (ua.REGIONS[0], ua.REGIONS[-1]):
            with self.subTest(header=header.name), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                pieces = (header, ua.PARTS[2])
                fixture(folder, pieces)
                receipts(folder, pieces)
                report = backup_audit.audit(folder / "absent", folder, user_backup=folder)
                user = report["user_area"]
                self.assertTrue(user["single_header_fixture_id"])
                self.assertEqual(user["gpt"], "not checked")
                self.assertEqual(user["partitions_verified"], [3])
                self.assertEqual(report["numbered_partitions_verified"], [])
                self.assertEqual(report["user_area_verified_bytes"], 0)

    def test_gate_excludes_complete_and_partial_fixtures_but_keeps_the_evidence(self):
        # Use real metadata and real receipts for the smaller, partial case.
        plan = (ua.REGIONS[0], *ua.PARTS[:2], ua.REGIONS[-1])
        fixture(self.root, plan)
        receipts(self.root, plan)
        report = backup_audit.audit(self.root / "absent", self.root, user_backup=self.root)
        user = report["user_area"]
        self.assertTrue(user["table"]["known_fixture_id"])
        self.assertEqual(user["partitions_verified"], [1, 2])
        self.assertEqual(user["verified_bytes"], sum(piece.size for piece in plan))
        self.assertEqual(report["numbered_partitions_verified"], [])
        self.assertEqual(report["user_area_verified_bytes"], 0)
        # The 15.76 GB fixture uses the same fast digest stub as the layout tests.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture(folder, ua.SPLIT)
            receipts(folder, ua.SPLIT, mock=True)
            with patch.object(ua, "_digest", return_value="a"*64):
                report = backup_audit.audit(folder / "absent", folder, user_backup=folder)
        user = report["user_area"]
        self.assertTrue(user["table"]["known_fixture_id"])
        self.assertTrue(user["complete"])
        self.assertEqual(user["verified_bytes"], ua.TOTAL)
        self.assertEqual(user["partitions_verified"], list(range(1, 11)))
        self.assertEqual(report["numbered_partitions_verified"], [])
        self.assertEqual(report["user_area_verified_bytes"], 0)
        self.assertFalse(report["hardware_ready"])

    @unittest.skipUnless(os.environ.get("ZERO_FULL_BACKUP_TEST") == "1", "optional 15.76 GB stream test")
    def test_full_size_stream(self):
        plan = ua.FORMATS["whole"]
        fixture(self.root, plan)
        receipts(self.root, plan)
        result = self.verify("matched")
        self.assertTrue(result["complete"])
        self.assertEqual(result["verified_bytes"], ua.TOTAL)
        self.assertEqual(result["critical_content"], dict(p1="all-00", p2="all-00", p8="all-00"))
        self.assertEqual(result["user_store"]["status"], "invalid")
        self.assertEqual(result["archive_comparison"]["p1_prefix"], "different")
        self.assertEqual(result["archive_comparison"]["p8"], "different")
        self.assertTrue(result["table"]["known_fixture_id"])
        self.assertEqual(len(result["content_warnings"]), 5)
        self.assertFalse(result["payload_validity_verified"])
        self.assertEqual(result["partitions_verified"], list(range(1, 11)))
        self.assertEqual(result["gpt"], "matched")


class Destination(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def stats(self, blocks, readonly=False, unit=4096):
        return patch.object(os, "fstatvfs", return_value=SimpleNamespace(
            f_frsize=unit, f_bsize=4096, f_bavail=blocks, f_blocks=10**9,
            f_flag=os.ST_RDONLY if readonly else 0))

    def test_estimate_and_receipt_across_all_layouts(self):
        for kind, pieces in ua.FORMATS.items():
            with self.subTest(kind=kind):
                expected = sum((i.size + 4095) // 4096 for i in pieces) + 1
                with self.stats(expected):
                    r = ua.space(kind, self.root)
                self.assertEqual(r["estimated_bytes"], expected * 4096)
                self.assertEqual(r["largest_file_bytes"], max(i.size for i in pieces))
                self.assertTrue(r["space_check_passed"])
                self.assertFalse(r["hardware_ready"])
                self.assertEqual(r["verified_bytes"], 0)
                with self.stats(expected-1, unit=0):
                    r = ua.space(kind, self.root)
                self.assertEqual(r["shortfall_bytes"], 4096)
                self.assertFalse(r["space_check_passed"])
                self.assertNotIn(str(self.root), json.dumps(r))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_readonly_unknown_and_invalid_mount(self):
        with self.stats(10**8, readonly=True):
            r = ua.space("split", self.root)
        self.assertTrue(r["read_only"])
        self.assertFalse(r["space_check_passed"])
        for bad in (-1, 10**9+1):
            with self.stats(bad), self.assertRaises(ValueError):
                ua.space("regions", self.root)

    def test_link_or_shared_destination_is_not_opened_for_stats(self):
        link = self.root / "alias"
        link.symlink_to(self.root)
        shared = self.root / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        with self.stats(1) as statvfs:
            for path in (link, shared, self.root/"missing", self.root/".."):
                with self.assertRaises(ValueError):
                    ua.space("whole", path)
            statvfs.assert_not_called()

    def test_directory_changed_during_check(self):
        dest = self.root / "dest"
        dest.mkdir(mode=0o700)
        original = os.fstatvfs

        def change(fd):
            dest.rename(self.root / "old")
            dest.mkdir(mode=0o700)
            return original(fd)

        with patch.object(os, "fstatvfs", side_effect=change), self.assertRaises(ValueError):
            ua.space("split", dest)

    def test_cli_suppresses_paths_and_cannot_mix_with_audit(self):
        def run(*args):
            return subprocess.run([sys.executable, "-m", ua.__name__, *args,
                                   "--check-space", self.root / "absent"],
                                  capture_output=True, text=True, timeout=10)
        bad = run("--plan", "whole")
        self.assertEqual(bad.returncode, 1)
        self.assertNotIn(str(self.root), bad.stdout + bad.stderr)
        self.assertFalse(json.loads(bad.stdout)["space"]["space_check_passed"])
        self.assertEqual(run("--bundle", self.root).returncode, 2)


if __name__ == "__main__":
    unittest.main()
