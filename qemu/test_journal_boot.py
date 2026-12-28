"""Cold boot the native ARM32 RAM reader with an isolated two-slot journal."""
from contextlib import contextmanager
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import journal


@unittest.skipUnless(sys.platform == "darwin" and amaro.LIVE_DTB.is_file(), "Requires Mac and saved AO5 DTB")
class JournalBoot(unittest.TestCase):
    def setUp(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "journal"
        self.book = self.root / "first.epub"
        shutil.copyfile(amaro.DEMO_SHELF[0], self.book)

    @contextmanager
    def boot(self, *, interrupted=False, recovery=None, reordered=False):
        # Rebuild the memory image from the same temporary journal on each
        # launch. No process, emulated RAM or writable disk survives a boot.
        with (tempfile.TemporaryDirectory(dir=self.root) as tmp,
              journal.profile(self.directory) as self.session):
            folder = Path(tmp)
            books = [amaro.DEMO_SHELF[1], self.book] if reordered else [self.book]
            self.index = books.index(self.book)
            args = amaro.reading_room(folder, amaro.LIVE_DTB, books,
                                      state=self.session, ram_shelf=True)
            self.assertIn("-kernel", args)
            for flag in ("-bios", "-drive", "-blockdev"):
                self.assertNotIn(flag, args)
            self.assertFalse((folder / "room.raw").exists())
            key = journal.key_for(self.session.ids[self.index])
            self.slots = [self.directory / journal.block_name(key, slot) for slot in (0, 1)]
            uart, guest = socket.socketpair()
            uart.settimeout(15)
            with uart, guest, uart.makefile("rb") as self.console:
                self.uart = uart
                fd = guest.fileno()
                args += ["-display", "none", "-nic", "none",
                         "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart"]
                with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.DEVNULL) as vm:
                    guest.close()
                    try:
                        for prefix in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", b"PASS RAM shelf records="):
                            self.expect(prefix)
                        if recovery is not None:
                            self.expect(recovery + b"\n")
                        yield
                        if interrupted:
                            self.assertIsNone(vm.poll())
                            vm.kill()  # No quit command or shutdown checkpoint.
                            self.assertLess(vm.wait(timeout=5), 0)
                        else:
                            self.expect(b"DONE micro", b"q")
                            self.assertEqual(vm.wait(timeout=5), 0)
                    finally:
                        if vm.poll() is None:
                            vm.kill()

    def expect(self, prefix, key=b"", *, generation=None):
        if key:
            self.uart.sendall(key)
        line = self.console.readline(2048)
        if generation is not None:
            self.assertRegex(line, f"^ZEROJNL1 {self.index} ".encode() + rb"[0-9a-f]{1024}\n\Z")
            self.assertTrue(self.session.consume(line))
            # Assert the new frame went to exactly the alternating slot
            # before accepting the guest's next screen.
            self.assertEqual(self.slots[(generation - 1) % 2].read_bytes(),
                             bytes.fromhex(line.split()[2].decode("ascii")))
            line = self.console.readline(2048)
        self.assertTrue(line.startswith(prefix), (line[:100], prefix))

    def screen(self, key, page, marks, generation=None, *, dark=False):
        name = "Read" if key else "Home"
        self.expect(f"ROOM {name} page={page} size=1 dark={str(dark).lower()} marks={marks} ".encode(),
                    key, generation=generation)

    def test_interruption_rename_torn_write_and_repair(self):
        with self.boot(interrupted=True):
            self.screen(b"", 1, 0)
            self.screen(b"r", 1, 0, 1)
            self.screen(b"n", 2, 0, 2)
            self.screen(b"b", 2, 1, 3)
            self.screen(b"n", 3, 1, 4)
        older, newest = self.slots
        intact = older.read_bytes()
        self.book = self.book.rename(self.root / "renamed.epub")
        with self.boot(recovery=b"JOURNAL recovered book=1 generation=4"):
            self.assertEqual(self.slots, [older, newest])
            self.screen(b"", 3, 1)
            self.screen(b"r", 3, 1)  # already opened, no redundant write
        with newest.open("r+b") as stream:
            stream.truncate(128)
        with self.boot(recovery=b"JOURNAL recovered book=1 generation=3"):
            self.screen(b"", 2, 1)
            self.screen(b"r", 2, 1)
            self.assertEqual(newest.stat().st_size, 128)
            self.screen(b"d", 2, 1, 4, dark=True)
            self.assertEqual(older.read_bytes(), intact)
        with self.boot(recovery=b"JOURNAL recovered book=2 generation=4", reordered=True):
            self.assertEqual(self.slots, [older, newest])
            self.screen(b"", 1, 0)  # unrelated edition stays in day mode
            self.expect(b"ROOM Library books=2 first=1 active=1 ", b"l")
            self.expect(b"ROOM Home page=2 size=1 dark=true marks=1 clips=0 book=2", b"2")
            self.screen(b"r", 2, 1, dark=True)
            # Removing it on page 2 proves the anchor survived, beyond the count.
            self.screen(b"b", 2, 0, 5, dark=True)

    def launch(self, keys, setup=""):
        script = """
import amaro
from qemu import journal
amaro.COCOA = "none"
amaro.battery.sample = lambda: 0
""" + setup + "\namaro.main()"
        result = subprocess.run(
            [sys.executable, "-c", script, "reader", "--ram-shelf", "--samples",
             "--journal-dir", str(self.directory.absolute())],
            cwd=Path(__file__).resolve().parents[1], input=keys,
            timeout=45, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr[-800:])
        self.assertTrue(result.stdout.endswith(b"DONE micro\n"))
        self.assertNotIn(b"ZEROJNL", result.stdout)
        return result

    def test_quota_on_second_book_preserves_all_positions(self):
        self.launch(b"rnbl2rnbq")
        def copies():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.directory.glob("*.jnl")}

        before = copies()
        self.assertEqual(sum(any(data) for data, _ in before.values()), 4)
        result = self.launch(b"rnbl2rnbq", """
import errno
import os
real_open = os.open
attempts = 0
def limited(name, flags, *args, **kwargs):
    global attempts
    if str(name).endswith(".jnl") and flags & os.O_RDWR:
        attempts += 1
        if attempts == 3:
            raise OSError(errno.EDQUOT, "private details")
        assert attempts < 3, "Opened another writable journal after quota"
    return real_open(name, flags, *args, **kwargs)
os.open = limited
""")
        self.assertEqual(result.stderr.count(journal.FULL_WARNING.encode()), 1)
        self.assertNotIn(b"private details", result.stderr)
        self.assertEqual(result.stdout.count(b"JOURNAL unconfirmed"), 1)
        for number in (b"1", b"2"):
            self.assertIn(b"JOURNAL recovered book=" + number + b" generation=3\n", result.stdout)
            self.assertRegex(result.stdout, rb"ROOM Read page=3 .* book=" + number + rb"\n")
        self.assertEqual(before, copies())
        reopened = self.launch(b"q").stdout
        self.assertEqual(reopened.count(b" generation=3\n"), 2)
        self.assertNotIn(b"unconfirmed", reopened)

    def test_launcher_late_confirmation_and_second_book(self):
        # The page made it to disk, but hold its reply until after the guest
        # deadline. Later edits to either edition must remain session-only.
        setup = """
import time
store = journal.Session._store
def delayed(session, *args, **kwargs):
    store(session, *args, **kwargs)
    if session.sequence == 1:
        time.sleep(4)
journal.Session._store = delayed
"""
        def launch(keys, delay=False):
            return self.launch(keys, setup if delay else "").stdout

        first = launch(b"rnbl2rnq", delay=True)
        self.assertIn(b"JOURNAL unconfirmed book=1 reason=timeout\n", first)
        self.assertIn(b"ROOM Read page=2 size=1 dark=false marks=1 ", first)
        self.assertRegex(first, rb"ROOM Read page=2 .* book=2\n")
        self.assertEqual(sum(any(p.read_bytes()) for p in self.directory.glob("*.jnl")), 2)
        second = launch(b"rbq")
        self.assertIn(b"JOURNAL recovered book=1 generation=2\n", second)
        self.assertNotIn(b"JOURNAL recovered book=2", second)
        self.assertNotIn(b"unconfirmed", second)
        self.assertIn(b"ROOM Home page=2 size=1 dark=false marks=0 ", second)
        self.assertIn(b"ROOM Read page=2 size=1 dark=false marks=1 ", second)
        self.assertIn(b"JOURNAL recovered book=1 generation=3\n", launch(b"q"))

    def test_both_corrupt_preserves_evidence(self):
        with self.boot():
            self.screen(b"", 1, 0)
            self.screen(b"r", 1, 0, 1)
            self.screen(b"n", 2, 0, 2)
        for path in self.slots:
            data = bytearray(path.read_bytes())
            data[0] ^= 0x80
            path.write_bytes(data)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.slots}
        with self.boot(recovery=b"JOURNAL unavailable book=1"):
            self.screen(b"", 1, 0)
            self.screen(b"r", 1, 0)
            self.screen(b"n", 2, 0)
            self.screen(b"b", 2, 1)
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.slots})
        self.assertEqual(set(self.directory.glob("*.jnl")), set(before))


if __name__ == "__main__":
    unittest.main()
