"""Synthetic, local-only checks for redacted boot area receipts."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stock.arm32 import backup_audit as check


def bundle(folder, area, value, catalog=False):
    folder.mkdir(mode=0o700, exist_ok=True)
    image = folder / (area + ".img")
    data = bytes([value]) * check.SIZE
    image.write_bytes(data)
    image.chmod(0o600)
    digest = hashlib.sha256(data).hexdigest()
    receipt = f"{digest}  {image.name}\n"
    suffix = ".boot1" if area == "boot1" else ""
    if catalog:
        (folder / "SHA256SUMS").write_text(receipt)
    else:
        for file in ["sha256" + suffix + ".txt", "mac" + suffix + ".sha256"]:
            (folder / file).write_text(receipt)
        label = "Boot1" if suffix else "Backup"
        (folder / ("status" + suffix + ".txt")).write_text(
            f"PW7-{label}-aabbcc\n8192+0 records in\n8192+0 records out\n"
            "4194304 bytes (4.0MB) copied, 1.0 seconds, 4.0MB/s\nComplete 4194304\n")
    return digest


class Backups(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.build = self.root / "work"
        self.saved = self.root / "boot1-backup"
        self.image = self.saved / "boot1.img"

    def audit(self):
        return check.audit(self.build, self.root)

    def test_missing(self):
        result = self.audit()
        self.assertEqual(result["areas"]["boot0"]["retained_copy"], "missing")
        self.assertNotEqual(result["integrity"], "passed")
        self.assertFalse(self.build.exists())

    def test_retained_and_working(self):
        bundle(self.root / "boot0-backup", "boot0", 0, catalog=True)
        digest = bundle(self.saved, "boot1", 1)
        result = self.audit()
        self.assertEqual(result["integrity"], "passed")
        self.assertEqual(result["areas"]["boot1"]["agreement"], "unavailable")
        bundle(self.build, "boot0", 0)
        bundle(self.build, "boot1", 1)
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        result = self.audit()
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})
        self.assertEqual(result["integrity"], "passed")
        self.assertEqual(result["areas"]["boot1"]["agreement"], "matched")
        self.assertEqual(result["numbered_partitions_verified"], [])
        self.assertFalse(result["hardware_ready"])
        self.assertEqual(result["recovery"], "unverified")
        for secret in [str(self.root), "aabbcc", digest]:
            self.assertNotIn(secret, json.dumps(result))

    def test_conflicting_valid_copies_and_links(self):
        bundle(self.root / "boot0-backup", "boot0", 0, catalog=True)
        bundle(self.saved, "boot1", 1)
        bundle(self.build, "boot1", 2)
        self.assertEqual(self.audit()["areas"]["boot1"]["agreement"], "conflict")
        self.assertNotEqual(self.audit()["integrity"], "passed")
        bundle(self.build, "boot1", 1)
        self.image.unlink()
        os.link(self.build / "boot1.img", self.image)
        self.assertEqual(self.audit()["areas"]["boot1"]["agreement"], "same file")
        self.assertNotEqual(self.audit()["integrity"], "passed")

    def test_duplicate_areas(self):
        bundle(self.root / "boot0-backup", "boot0", 1, catalog=True)
        bundle(self.saved, "boot1", 1)
        self.assertNotEqual(self.audit()["integrity"], "passed")

    def invalid(self):
        self.assertEqual(self.audit()["areas"]["boot1"]["retained_copy"], "invalid")

    def test_receipts(self):
        digest = bundle(self.saved, "boot1", 1)
        for name, text in [("mac.boot1.sha256", f"{digest}  boot0.img\n"),
                           ("sha256.boot1.txt", "0" * 64 + "  boot1.img\n"),
                           ("status.boot1.txt", "Complete 4194304\n"),
                           ("status.boot1.txt", "x" * 1025)]:
            with self.subTest(name=name):
                path = self.saved / name
                original = path.read_bytes()
                path.write_text(text)
                self.invalid()
                path.write_bytes(original)
        (self.saved / "mac.boot1.sha256").unlink()
        self.invalid()

    def test_partial_corrupt_and_exposed(self):
        bundle(self.saved, "boot1", 1)
        self.saved.chmod(0o755)
        self.invalid()
        self.saved.chmod(0o700)
        self.image.chmod(0o644)
        self.invalid()
        self.image.chmod(0o600)
        with self.image.open("r+b") as stream:
            stream.write(b"x")
            stream.flush()
            self.invalid()
            for size in [check.SIZE + 1, check.SIZE - 1]:
                stream.truncate(size)
                self.invalid()

    def test_symlink_and_fifo(self):
        bundle(self.saved, "boot1", 1)
        moved = self.image.rename(self.root / "other")
        self.image.symlink_to(moved)
        self.invalid()
        self.image.unlink()
        os.mkfifo(self.image, 0o600)
        self.invalid()
        moved.replace(self.image)
        other = self.saved.rename(self.root / "elsewhere")
        self.saved.symlink_to(other)
        self.invalid()

    def pair(self):
        return (bundle(self.root / "boot0-backup", "boot0", 0, catalog=True),
                bundle(self.saved, "boot1", 1))

    def test_retained_pair_and_original_modes(self):
        digests = self.pair()
        bundle(self.build, "boot1", 1)
        (self.build / "boot1.img").chmod(0o700)
        (self.build / "sha256.boot1.txt").chmod(0o755)
        (self.saved / "status.boot1.txt").chmod(0o644)
        self.image.chmod(0o400)
        with ExitStack() as stack:
            rows = check.retained_pair(stack, self.root)
        for number, (digest, identity) in enumerate(rows):
            info = (self.root / f"boot{number}-backup" / f"boot{number}.img").stat()
            self.assertEqual(identity, (info.st_dev, info.st_ino))
            self.assertEqual(digest, digests[number])
        self.assertEqual(self.audit()["integrity"], "passed")

    def test_unrelated_hardlinks_and_aliased_receipts(self):
        self.pair()
        other = self.root / "extra"
        for path in (self.image, self.saved / "sha256.boot1.txt",
                     self.saved / "mac.boot1.sha256", self.saved / "status.boot1.txt",
                     self.root / "boot0-backup" / "SHA256SUMS"):
            with self.subTest(name=path.name):
                os.link(path, other)
                self.assertNotEqual(self.audit()["integrity"], "passed")
                with self.assertRaises(ValueError), ExitStack() as stack:
                    check.retained_pair(stack, self.root)
                other.unlink()
        receipt = self.saved / "mac.boot1.sha256"
        receipt.unlink()
        os.link(self.saved / "sha256.boot1.txt", receipt)
        self.invalid()

    def test_change_to_boot0_while_reading_boot1(self):
        self.pair()
        early = self.root / "boot0-backup" / "boot0.img"
        read = check._file
        changed = []

        def change(*args, **kwargs):
            result = read(*args, **kwargs)
            if args[2] == "status.boot1.txt":
                with early.open("r+b") as stream:
                    stream.write(b"x")
                changed.append(True)
            return result

        with patch.object(check, "_file", change):
            result = self.audit()
        self.assertEqual(changed, [True])
        self.assertEqual(result["areas"]["boot0"]["retained_copy"], "invalid")
        self.assertEqual(result["areas"]["boot1"]["retained_copy"], "verified")
        self.assertNotEqual(result["integrity"], "passed")

    def test_shared_stack_detects_late_replacement_and_permission_change(self):
        self.pair()
        catalog = self.root / "boot0-backup" / "SHA256SUMS"
        with self.assertRaises(ValueError), ExitStack() as stack:
            check.retained_pair(stack, self.root)
            old = catalog.rename(self.root / "earlier")
            catalog.write_bytes(old.read_bytes())
        with self.assertRaises(ValueError), ExitStack() as stack:
            check.retained_pair(stack, self.root)
            self.image.chmod(0o644)
        self.image.chmod(0o600)
        with self.assertRaises(ValueError), ExitStack() as stack:
            check.retained_pair(stack, self.root)
            os.link(self.image, self.root / "extra")

    def test_shared_stack_rejects_moved_directory_and_missing_or_duplicate_areas(self):
        with self.assertRaises(ValueError), ExitStack() as stack:
            check.retained_pair(stack, self.root)
        self.pair()
        with self.assertRaises(ValueError), ExitStack() as stack:
            check.retained_pair(stack, self.root)
            self.saved.rename(self.root / "elsewhere")
            bundle(self.saved, "boot1", 1)
        bundle(self.saved, "boot1", 0)
        with self.assertRaises(ValueError) as exc, ExitStack() as stack:
            check.retained_pair(stack, self.root)
        self.assertNotIn(str(self.root), str(exc.exception))

    def test_working_copy_appearing_mid_audit(self):
        self.pair()
        read = check._file

        def add_working(*args, **kwargs):
            result = read(*args, **kwargs)
            if args[2] == "status.boot1.txt":
                bundle(self.build, "boot0", 2)
            return result

        with patch.object(check, "_file", add_working):
            result = self.audit()
        self.assertEqual(result["areas"]["boot0"]["working_copy"], "invalid")
        self.assertNotEqual(result["integrity"], "passed")

    def test_boot_receipt_stays_pinned_through_user_area_scan(self):
        self.pair()
        user = check.user_area.audit()

        def changed(_):
            (self.saved / "sha256.boot1.txt").write_text("changed")
            return user

        with patch.object(check.user_area, "audit", changed):
            self.invalid()
