"""Synthetic export through a fake MTP link. No physical device or discovery.

Replace the fixed AO5 inputs in a temporary script before execution. No path
or test shim can select a real input in the checked-in shell program.
"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from qemu import storage_fixture
from . import compact, compare_backup, layout, user_area
from .test_kernel_profile import sample

ROOT = Path(__file__).resolve().parents[2]
REMOTE = "Zero-AO5-ABC123"


class VirtualAO5:
    def __init__(self, root, *, known=True):
        self.root = root
        self.output = root / "shared"
        self.output.mkdir(mode=0o700)
        self.sys = root / "sys"
        (self.sys / "queue").mkdir(parents=True)
        (self.sys / "queue/logical_block_size").write_text("512\n")
        (self.sys / "size").write_text(f"{layout.CAPACITY}\n")
        (self.sys / "dev").write_text("252:0\n")
        (root / "model").write_bytes(b"MT8113 Bellatrix device for AO5\0")
        (root / "mounts").write_text("fsp shared fuse.fsp rw,nosuid,nodev,noexec 0 0\n")
        for number, (start, end, label) in enumerate(layout.CAPTURE, 1):
            node = self.sys / f"mmcblk0p{number}"
            node.mkdir()
            for name, value in (("start", start), ("size", end - start), ("dev", f"252:{number}"),
                                ("uevent", f"DEVNAME=mmcblk0p{number}\nPARTNAME={label}")):
                (node / name).write_text(f"{value}\n")
        self.disk = root / "card"
        with self.disk.open("xb") as disk:
            disk.truncate(8 << 20)
            if disk.tell() or os.fstat(disk.fileno()).st_blocks >= 16384:
                raise unittest.SkipTest("requires sparse temporary storage")
            disk.truncate(user_area.TOTAL)
            fixture = storage_fixture.DISK if known else b"generated-test!!"
            with patch.object(storage_fixture, "DISK", fixture):
                metadata = storage_fixture.make_metadata()
            for pos, data in metadata.items():
                disk.seek(pos)
                disk.write(data)
            disk.seek(user_area.PARTS[0].start)
            disk.write(sample())
            for piece in compare_backup.COMPACT:
                if piece != compare_backup.COMPACT[-1]:
                    disk.seek(piece.end - 1)
                    disk.write(b"z")
            disk.seek(user_area.PARTS[1].end)
            disk.write(b"outside")
        self.disk.chmod(0o400)
        text = Path(__file__).with_name("compact.sh").read_text()
        for original, replacement in (
                ("disk=/dev/mmcblk0", 'disk="$PWD/card"'),
                ("sys=/sys/block/mmcblk0", 'sys="$PWD/sys"'),
                ("model=/sys/firmware/devicetree/base/model", 'model="$PWD/model"'),
                ("mounts=/proc/mounts", 'mounts="$PWD/mounts"'),
                ("shared=/mnt/us", "shared=shared"),
                ('[ -b "$disk" ]', '[ -f "$disk" ]'),
                ('''$(stat -c '%t:%T' "$disk")''', "fc:0")):
            if text.count(original) != 1:
                raise ValueError("Unexpected shell fixture")
            text = text.replace(original, replacement)
        if any(name in text for name in ("/dev/mmc", "/proc/", "/sys/", "shared=/mnt")):
            raise ValueError("Unexpected system path in fixture")
        self.text = text

    def run(self, *args, change=None, shell="/bin/sh"):
        text = self.text if not change else change(self.text)
        return subprocess.run([shell, "-s", "--", *args], input=text, capture_output=True,
                              cwd=self.root, timeout=25, text=True, env={"PATH": "/usr/bin:/bin"})

    def export(self):
        result = self.run("--export")
        if result.returncode:
            raise AssertionError(result.stderr)
        batch, = self.output.iterdir()
        if not compact.REMOTE.fullmatch(batch.name):
            raise AssertionError("Unexpected output name")
        return batch


def receipts(batch):
    lines = []
    for piece in compare_backup.COMPACT:
        digest = hashlib.sha256((batch / piece.name).read_bytes()).hexdigest()
        lines.append(f"{digest}  {piece.name}\n")
    return "".join(lines)


class Export(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.device = VirtualAO5(Path(tmp.name).resolve())

    def test_no_implicit_export_and_no_data_on_mismatch(self):
        for args in ([], ["--export", "other"], ["--help"]):
            self.assertEqual(self.device.run(*args).returncode, 2)
        self.assertEqual(self.device.run("--check").returncode, 0)
        for path, value in (("sys/size", "30777343"), ("sys/queue/logical_block_size", "4096"),
                            ("sys/mmcblk0p1/size", "26623"), ("sys/mmcblk0p2/start", "28671"),
                            ("sys/mmcblk0p10/uevent", "PARTNAME=kernel"), ("sys/dev", "253:0"),
                            ("model", "another device"), ("mounts", "fsp shared fuse.fsp ro,nosuid")):
            p = self.device.root / path
            before = p.read_bytes()
            p.write_text(value + "\n")
            with self.subTest(path=path):
                self.assertEqual(self.device.run("--export").returncode, 1)
            p.write_bytes(before)
        self.assertFalse(list(self.device.output.iterdir()))

    def test_exact_regions_and_source_receipts(self):
        before = self.device.disk.stat()
        batch = self.device.export()
        self.assertEqual(set(compact.SIZES), {p.name for p in batch.iterdir()})
        self.assertEqual((batch / "SHA256SUMS").read_text(), receipts(batch))
        self.assertEqual(sum(p.stat().st_size for p in batch.iterdir()), 23085894)
        self.assertEqual(self.device.disk.stat().st_mtime_ns, before.st_mtime_ns)
        with self.device.disk.open("rb") as src:
            for piece in compare_backup.COMPACT:
                src.seek(piece.start)
                self.assertEqual((batch / piece.name).read_bytes(), src.read(piece.size))
        info = compact.audit(batch)
        self.assertEqual(info["status"], "review")
        self.assertEqual(info["verified_bytes"], 23085568)
        self.assertEqual(info["evidence"]["partitions_verified"], [1, 2])
        self.assertEqual(info["evidence"]["content_warnings"], ["generated test disk identifier"])
        self.assertFalse(info["hardware_ready"] or info["complete_user_area"])
        self.assertNotIn(str(batch), json.dumps(info))

    def test_late_reread_error_or_data_change_never_completes(self):
        for failure in ("false", "printf x", "exit 1"):
            def change(text):
                return text.replace('raw "$@" || printf', '( raw "$@"; ' + failure + ' ) || printf')
            with self.subTest(failure=failure):
                self.assertNotEqual(self.device.run("--export", change=change).returncode, 0)
                self.assertFalse(list(self.device.output.glob("*/SHA256SUMS")))

    def test_incomplete_extra_and_stale_items(self):
        batch = self.device.export()
        extra = batch / "other"
        extra.touch()
        self.assertEqual(compact.audit(batch)["verified_bytes"], 0)
        extra.unlink()
        tail = batch / "mmcblk0.tail.img"
        with tail.open("r+b") as image:
            image.write(b"bad")
        self.assertEqual(compact.audit(batch)["verified_bytes"], 0)
        (batch / "SHA256SUMS").write_text(receipts(batch))
        self.assertEqual(compact.audit(batch)["verified_bytes"], 0)
        tail.unlink()
        self.assertEqual(compact.audit(batch)["verified_bytes"], 0)



@unittest.skipUnless(shutil.which("pkg-config") and shutil.which("cc"), "requires cc and pkg-config")
class FakeTransfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        flags = subprocess.run(["pkg-config", "--cflags", "libmtp"], capture_output=True, text=True)
        if flags.returncode:
            raise unittest.SkipTest("requires libmtp headers")
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        cls.exe = Path(build.name).resolve() / "fake-pull"
        # No libmtp linkage. Any protocol call other than the fake read
        # operations declared in mtp_device.c fails at link time.
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-std=c11",
                        *shlex.split(flags.stdout), "stock/mtp_pull.c", "tests/mtp_device.c",
                        "-o", cls.exe], cwd=ROOT, check=True)
        cls.exe.chmod(0o700)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.batch = VirtualAO5(self.base, known=False).export()
        self.parent = self.base / "private"
        self.parent.mkdir(mode=0o700)
        self.parent.chmod(0o700)
        self.dest = self.parent / REMOTE
        self.log = self.parent / "fake.log"
        tool = patch.object(compact, "TOOL", self.exe)
        tool.start()
        self.addCleanup(tool.stop)

    def pull(self, fault="none"):
        with patch.dict(os.environ, SCENARIO="compact", FAKE_BATCH=str(self.batch), FAKE_FAULT=fault):
            result = compact.receive(REMOTE, self.parent)
        self.assertNotIn(str(self.parent), json.dumps(result))
        self.assertFalse(result["complete_user_area"] or result["hardware_ready"])
        return result

    def test_one_session_and_independent_comparison(self):
        result = self.pull()
        self.assertEqual(result["status"], "matched", result)
        self.assertEqual(result["transport"], "two reads matched")
        self.assertEqual(result["verified_bytes"], 23085568)
        self.assertEqual(self.log.read_text().strip(), "1 1 1 1 2 2 2 2 2")
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o700)
        for name in compact.SIZES:
            self.assertEqual(stat.S_IMODE((self.dest/name).stat().st_mode), 0o600)
            self.assertEqual((self.dest/name).read_bytes(), (self.batch/name).read_bytes())
        comparison = compare_backup.compare_compact(self.batch, self.dest)
        self.assertEqual(comparison["comparison"], "matched")
        self.assertEqual(comparison["compared_bytes"], result["verified_bytes"])
        self.assertEqual(compare_backup.compare(self.batch, self.dest)["comparison"], "unverified")
        self.log.unlink()
        self.assertEqual(self.pull()["status"], "unverified")
        self.assertFalse(self.log.exists())

    def test_failure_on_last_read_cannot_publish(self):
        for fault in ("short", "change", "drop"):
            with self.subTest(fault=fault):
                result = self.pull(fault)
                self.assertEqual(result["verified_bytes"], 0)
                self.assertEqual(self.log.read_text().strip(), "1 1 1 1 2 2 2 2 2")
                self.log.unlink()
                self.assertEqual(list(self.parent.iterdir()), [])

    def test_same_bytes_twice_do_not_prove_integrity(self):
        with (self.batch/"mmcblk0p1.img").open("r+b") as out:
            out.seek(-1, os.SEEK_END)
            out.write(b"x")
        result = self.pull()
        self.assertEqual(result["transport"], "two reads matched")
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["verified_bytes"], 0)
        self.assertTrue(self.dest.is_dir())

    def test_blank_waveform_requires_review(self):
        (self.batch / "mmcblk0p2.img").write_bytes(bytes(8 << 20))
        (self.batch / "SHA256SUMS").write_text(receipts(self.batch))
        result = self.pull()
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["evidence"]["critical_content"]["p2"], "all-00")

    def test_no_connection_on_bad_preflight(self):
        with patch.object(compact.subprocess, "run") as run:
            for path in ("", "../secret", "Zero-AO5-ABC12", "Zero-AO5-ABC123/extra", REMOTE+"\n"):
                self.assertEqual(compact.receive(path, self.parent)["status"], "unverified")
            self.parent.chmod(0o755)
            self.assertEqual(self.pull()["status"], "unverified")
            self.parent.chmod(0o700)
            with patch.object(compact.private_file, "destination_stats") as stats:
                stats.return_value.f_frsize = 4096
                stats.return_value.f_bavail = 8191
                stats.return_value.f_flag = 0
                self.assertEqual(self.pull()["status"], "unverified")
            link = self.base / "link"
            link.symlink_to(self.parent)
            self.assertEqual(compact.receive(REMOTE, link)["status"], "unverified")
            self.dest.symlink_to(self.base / "missing")
            self.assertEqual(self.pull()["status"], "unverified")
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
