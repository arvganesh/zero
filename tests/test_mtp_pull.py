"""Offline only. The executable under test contains no USB or MTP library."""
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ("report.txt", "documents/book.epub", "documents/log.txt")


@unittest.skipUnless(sys.platform in ("darwin", "linux") and shutil.which("pkg-config")
                     and shutil.which("cc"), "requires cc and pkg-config")
class MtpPull(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        flags = subprocess.run(["pkg-config", "--cflags", "libmtp"],
                               capture_output=True, text=True)
        if flags.returncode:
            raise unittest.SkipTest("requires libmtp headers")
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        cls.exe = Path(build.name) / "fake-pull"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-std=c11",
                        *shlex.split(flags.stdout), "stock/mtp_pull.c",
                        "tests/mtp_device.c", "-o", cls.exe], cwd=ROOT, check=True)

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        self.dest = self.folder / "batch"

    def invoke(self, mode, *paths, expected=1, trace=False, events=("init", "open", "release")):
        r = subprocess.run([self.exe, "--pull", "batch", *paths], cwd=self.folder,
                           capture_output=True, text=True, timeout=5,
                           env={**os.environ, "SCENARIO": mode, "ZERO_MTP_TRACE": "1" if trace else "0"})
        self.errors = r.stderr
        self.assertEqual(r.returncode, expected, r)
        self.assertEqual([line for line in r.stdout.splitlines()
                          if line in ("init", "open", "release")], list(events))
        self.assertFalse(list(self.folder.glob(".pw7-partial-*")))
        return r.stdout.splitlines().count("read")

    def test_one_session_two_reads_each(self):
        self.assertEqual(self.invoke("ok", *FILES, expected=0), 6)
        self.assertNotIn(" MTP ", self.errors)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o700)
        for i, name in enumerate(FILES, 2):
            p = self.dest / Path(name).name
            self.assertEqual(p.read_bytes(), bytes([i]) * 10007)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_bad_requests_never_touch_mtp(self):
        for path in ("", "../file", "/etc", "x//y", "a/./z", "x/", ".hidden",
                     "bad\nname", "documents/REPORT.TXT", "a:b"):
            with self.subTest(path=path):
                self.invoke("ok", "report.txt", path, events=())
        self.dest.symlink_to("missing")
        self.invoke("ok", *FILES, events=(), expected=2)
        self.assertTrue(self.dest.is_symlink())

    def test_wrong_device(self):
        for mode in ("other", "many"):
            self.invoke(mode, *FILES, events=("init",))
        self.assertFalse(self.dest.exists())

    def test_preflight_resolves_entire_batch(self):
        for mode in ("model", "two", "identify-error", "storage-error", "list", "duplicate", "foreign", "alias", "huge"):
            with self.subTest(mode=mode):
                self.assertEqual(self.invoke(mode, *FILES), 0)
        for path in ("documents", "report.txt/nested", "documents/missing"):
            self.assertEqual(self.invoke("ok", "report.txt", path), 0)
        self.assertFalse(self.dest.exists())

    def test_dropped_or_changed_second_file_discards_whole_batch(self):
        for mode in ("short", "long", "different", "error", "disconnect"):
            with self.subTest(mode=mode):
                self.assertEqual(self.invoke(mode, *FILES), 4)
                self.assertFalse(self.dest.exists())

    def test_trace_separates_release_from_transfer_failure(self):
        for mode, last, stages in (
            ("disconnect", 4, ["verify 2", "failed", "release", "released", "stopped"]),
            ("ok", 6, ["verify 3", "verified", "release", "released", "published"]),
        ):
            with self.subTest(mode=mode):
                reads = self.invoke(mode, *FILES, expected=int(mode != "ok"), trace=True)
                self.assertEqual(reads, last)
                events = []
                for line in self.errors.splitlines():
                    if " MTP " in line:
                        self.assertRegex(line, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3} MTP [a-z-]+( [1-3])?$")
                        events.append(line.split(" MTP ")[1])
                self.assertEqual(events[:9], ["detect", "open", "identify", "storage",
                                             "resolve 1", "list 1", "resolve 2", "list 2", "resolve 3"])
                self.assertEqual(events[-5:], stages)
                self.assertEqual(events.count("release"), 1)
                for name in FILES:
                    self.assertNotIn(Path(name).name, self.errors)

    def test_destination_created_during_transfer(self):
        self.assertEqual(self.invoke("race", *FILES), 6)
        self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
