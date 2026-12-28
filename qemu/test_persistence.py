"""Native profile transactions and cold reboots on the AO5 emulator."""
import json
from pathlib import Path
import os
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import notebook, persistence


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "a.epub"
        self.path.write_bytes(b"first edition")

    def attach(self, state, body=b"text"):
        header = b"INKROOM1" + struct.pack("<5H", 1, 0, 3, 3, 3)
        volume = [(0, header), (0, b"chapter")] + [(0, body)] * 9
        state.attach_book(self.path, volume)
        state.attach_shelf(b"INKSHLF2")
        return volume[0][1][2048:]

    def test_notebook(self):
        note = dict(page="/body/p.1", pos0="/body/p.1", pos1="/body/p.5",
                    pageno=1, text="Café", note="An idea", datetime="2026-12-21 10:00:00", drawer="lighten")
        data = dict(annotations=[note], spacing=120, left=30, right=30, weight=0.5, face="Noto Sans")
        with persistence.profile(self.folder) as profile:
            self.attach(profile)
            frame = b"ZERONOTES1 0 " + notebook.encode(data)
            profile.consume(frame + b"\n")
            profile.consume(frame[:-4])
            for bad in (dict(data, annotations=[dict(note, pos1="bad")]),
                        dict(data, annotations=[dict(note, note="x"*notebook.LIMIT)]),
                        dict(data, annotations=[dict(note, script=True)]), dict(data, left=-10)):
                with self.assertRaises(ValueError):
                    profile.consume(b"ZERONOTES1 0 " + json.dumps(bad).encode() + b"\n")
            self.assertEqual(json.loads(profile.notebook(0)), data)
            self.assertIn("An idea", notebook.export(profile.db, "markdown"))
            self.assertEqual(json.loads(notebook.export(profile.db, "json"))["documents"][0]["entries"], [note])
        with persistence.profile(self.folder) as profile:
            self.path = self.path.rename(self.folder / "new.epub")
            self.attach(profile)
            self.assertEqual(json.loads(profile.notebook(0)), data)
            self.attach(profile, b"other layout")
            self.assertIsNone(profile.notebook(1))
            profile.consume(b"ZERONOTES1 0 " + notebook.encode(dict(data, annotations=[])) + b"\n")
            self.assertFalse(json.loads(profile.notebook(0))["annotations"])

    def test_interrupted_notebook_and_full_storage(self):
        # Force a real, unclean process exit in the transaction, with a cache
        # small enough for dirty pages to spill before the simulated crash.
        note = dict(page="/body/p.1", pageno=1, note="Keep this note",
                    datetime="2026-12-21 10:00:00")
        data = dict(annotations=[note], spacing=120, left=30, right=30, weight=0.5, face="Noto Sans")
        with persistence.profile(self.folder) as state:
            self.attach(state)
            state.consume(b"INKSAVE1 0 2 1 1 0 1 1 2 3\n")
            state.consume(b"ZERONOTES1 0 " + notebook.encode(data) + b"\n")
            edition = state.ids[0]
        update = dict(data, annotations=[dict(note, note="X" * 160_000)])
        packet = b"ZERONOTES1 0 " + notebook.encode(update) + b"\n"
        child = """
import os, sys
from pathlib import Path
from qemu import persistence
with persistence.profile(Path(sys.argv[1])) as session:
    session.ids.append(sys.argv[2])
    session.titles.append("Fixture")
    session.db.execute("PRAGMA cache_size=2")
    put = session.put
    def interrupted(key, value):
        put(key, value)
        if session.db.in_transaction:
            os._exit(86)
    session.put = interrupted
    session.consume(sys.stdin.buffer.read())
"""
        result = subprocess.run([sys.executable, "-c", child, self.folder, edition],
                                input=packet, cwd=Path(__file__).resolve().parents[1], timeout=15)
        self.assertEqual(result.returncode, 86)
        with persistence.profile(self.folder) as state:
            self.attach(state)
            self.assertEqual(json.loads(state.notebook(0)), data)
            count = state.db.execute("PRAGMA page_count").fetchone()[0]
            state.db.execute(f"PRAGMA max_page_count={count}")
            with self.assertRaises(sqlite3.OperationalError) as error:
                state.consume(packet)
            self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        with persistence.profile(self.folder) as state:
            self.attach(state)
            self.assertEqual(state.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(json.loads(state.notebook(0)), data)
            self.assertEqual(state.get(edition, None), [2, 1, 1, 1, 1, 2, 3])

    def test_ko_checkpoint(self):
        with persistence.profile(self.folder) as profile:
            self.attach(profile)
            profile.consume(b"INKSAVE1 0 2 1 1 1 1 1 2 3\n")
            profile.consume(b"ZEROKO1 0 11 40 26 2f626f6479\n")
            profile.consume(b"ZEROKO1 0 12 40 26 -")  # truncated
            for bad in (b"1 2 3 18 -", b"0 9 8 27 -", b"0 1 3 1 -", b"0 1 3 20 ab",
                        b"0 2 5 22 2f0", b"0 1 4 29 2f00", b"0 1 4 30 " + b"aa" * 257):
                with self.assertRaises(ValueError):
                    profile.consume(b"ZEROKO1 " + bad + b"\n")
        with persistence.profile(self.folder) as profile:
            data=self.attach(profile)
            self.assertEqual(data[:19],struct.pack("<8sHBBB3H",b"INKSAVE1",2,1,1,1,1,2,3))
            self.assertEqual(data[1024:],struct.pack("<7sHHBH",b"ZEROKO1",11,40,26,5)+b"/body")
            self.path.write_bytes(b"changed")
            self.assertEqual(self.attach(profile), b"")

    def test_atomic_and_validated(self):
        with persistence.profile(self.folder) as state:
            self.assertEqual(self.attach(state), b"")
            self.assertFalse(state.consume(b"ROOM Home\n"))
            state.consume(b"INKSAVE1 0 2 1 1 1 1 1 2 3\n")
            state.consume(b"INKSAVE1 0 3 1 1 0 0")  # missing terminator
            for bad in (b"1 1 0 0 0 0", b"0 4 0 0 0 0", b"0 1 3 0 0 0", b"0 1 1 1 0 1 0 2 3",
                        b"0 3 1 1 1 49", b"0 3 1 1 1 1 1 2", b"0 1 1 x 0 0"):
                with self.assertRaises(ValueError):
                    state.consume(b"INKSAVE1 " + bad + b"\n")
            # Interrupt the second half of a transaction after the page write.
            state.db.execute("""CREATE TEMP TRIGGER interrupt BEFORE INSERT ON reader_v1
                WHEN NEW.key='shelf' BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                state.consume(b"INKSAVE1 0 3 1 1 0 0\n")
        with persistence.profile(self.folder) as state:
            self.assertEqual(state.dark, 1)
            self.assertEqual(self.attach(state), struct.pack("<8sHBBB3H", b"INKSAVE1", 2, 1, 1, 1, 1, 2, 3))

    def test_edition_and_layout_identity(self):
        with persistence.profile(self.folder) as state:
            self.attach(state)
            state.consume(b"INKSAVE1 0 1 2 1 0 0\n")
        self.path = self.path.rename(self.folder / "renamed.epub")
        with persistence.profile(self.folder) as state:
            with self.assertRaisesRegex(ValueError, "unavailable"):
                state.previous_books()
            self.assertTrue(self.attach(state))
        with persistence.profile(self.folder) as state:
            self.assertFalse(self.attach(state, b"changed layout"))
        self.path.write_bytes(b"second edition")
        with persistence.profile(self.folder) as state:
            self.assertFalse(self.attach(state))

    def test_stdio_transport(self):
        with persistence.profile(self.folder) as state:
            self.attach(state)
            with patch("sys.stdout") as out:
                persistence.run([sys.executable, "-c",
                                 "print('INKSAVE1 0 2 2 1 1 0');print('ROOM Read')"], state)
                out.buffer.write.assert_called_once_with(b"ROOM Read\n")
            self.assertEqual(state.get(state.ids[0], None), [2, 2, 1, 0])

    def test_ephemeral(self):
        with persistence.profile(None) as state:
            self.assertIsNone(state)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_full_shelf_and_marks(self):
        # Same bytes repeated 32 times. Each occurrence gets its own position.
        with persistence.profile(self.folder) as state:
            for _ in range(32):
                self.attach(state)
            state.consume(b"INKSAVE1 31 3 1 1 0 48" + b" 1 2 3" * 48 + b"\n")
        with persistence.profile(self.folder) as state:
            self.assertEqual(len(state.previous_books()), 32)
            for _ in range(31):
                self.assertFalse(self.attach(state))
            self.assertEqual(len(self.attach(state)), 13 + 48 * 6)
            self.assertEqual(state.order, [31, *range(31)])


class ColdBoot(unittest.TestCase):
    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko_restart(self):
        """Resume the real KOReader after an abrupt quit without a writable guest disk."""
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            for attempt in range(2):
                folder = root / str(attempt)
                folder.mkdir()
                with persistence.profile(root) as state:
                    args = amaro.reading_room(folder, amaro.LIVE_DTB, [amaro.DEMO_SHELF[0]],
                                              ko=True, state=state)
                    with subprocess.Popen(args + ["-display", "none", "-serial", "stdio"],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
                        def expect(prefix, key=b""):
                            if key:
                                vm.stdin.write(key)
                                vm.stdin.flush()
                            for _ in range(50):
                                line = vm.stdout.readline()
                                self.assertTrue(line, "KOReader quit unexpectedly")
                                if state.consume(line):
                                    continue
                                print(line.decode().strip(), flush=True)
                                if line.startswith(prefix):
                                    return line
                            self.fail(prefix)
                        previous = signal.signal(signal.SIGALRM, lambda *_: self.fail("KOReader timeout"))
                        signal.alarm(100)
                        try:
                            expect(b"ROOM Home")
                            if attempt == 0:
                                first = expect(b"KO reading book=1 page=1 ", b"r")
                                size = int(first.split(b"size=")[1])
                                resized = expect(b"KO reading book=1 ", b"+")
                                self.assertIn(f"size={size+2}".encode(), resized)
                                before = expect(b"KO reading book=1 page=2 ", b"n")
                                saved = state.get("ko:" + state.ids[0], None)
                                self.assertEqual(saved[0], 2)
                                self.assertTrue(saved[3].startswith("2f"), saved)
                                expect(b"KO frame=", b"b")
                                for _ in range(8):
                                    if state.notebook(0) and json.loads(state.notebook(0))["annotations"]:
                                        break
                                    expect(b"KO frame=", b"t")
                                record = json.loads(state.notebook(0))
                                self.assertEqual(len(record["annotations"]), 1)
                                vm.kill()
                            else:
                                after = expect(b"KO reading book=1 ", b"r")
                                self.assertEqual(before, after)
                                self.assertIn(b"saved=1 marked=1", expect(b"KO frame=", b"t"))
                                # Exit before the guest responds to deletion.
                                expect(b"DONE micro", b"bq")
                                self.assertEqual(json.loads(state.notebook(0))["annotations"], [])
                                self.assertEqual(vm.wait(timeout=10), 0)
                        finally:
                            signal.alarm(0)
                            signal.signal(signal.SIGALRM, previous)
                            if vm.poll() is None:
                                vm.kill()

    def test_restart(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            first, second = [root / path.name for path in amaro.DEMO_SHELF[:2]]
            for original, local in zip(amaro.DEMO_SHELF, [first, second]):
                shutil.copyfile(original, local)
            self.launch(root, [first, second], restart=False)
            renamed = first.rename(root / "renamed.epub")
            self.launch(root, [second, renamed], restart=True)
            with persistence.profile(root) as state:
                self.assertEqual(state.previous_books(), [second.resolve(), renamed.resolve()])

    def launch(self, root, books, restart):
        folder = root / ("after" if restart else "before")
        folder.mkdir()
        with persistence.profile(root) as state:
            args = amaro.reading_room(folder, amaro.LIVE_DTB, books, state=state)
            args += ["-display", "none", "-serial", "stdio"]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
                def screen(key, *expected):
                    if key:
                        vm.stdin.write(key)
                        vm.stdin.flush()
                    for _ in range(24):
                        line = vm.stdout.readline()
                        self.assertTrue(line, "unexpected shutdown")
                        if state.consume(line):
                            continue
                        if line.startswith(b"ROOM "):
                            for part in expected:
                                self.assertIn(part, line.decode())
                            return
                    self.fail("missing room screen")

                def timeout(*_):
                    raise TimeoutError("reader did not respond")

                previous = signal.signal(signal.SIGALRM, timeout)
                signal.alarm(50)
                try:
                    if not restart:
                        screen(None, "Home page=1", "book=1")
                        screen(b"r", "Read page=1")
                        screen(b"+", "size=2")
                        screen(b"n", "Read page=2")
                        screen(b"b", "marks=1")
                        screen(b"d", "dark=true")
                        screen(b"l", "Library")
                        screen(b"2", "book=2")
                        screen(b"r", "Read page=1")
                        screen(b"n", "Read page=2")
                        screen(b"l", "Library")
                        screen(b"r", "filter=Reading")
                        screen(b"s", "az=true")
                        vm.kill()  # Never ask the reader to exit or flush.
                    else:
                        screen(None, "Home page=2 size=1 dark=true marks=0", "book=1")
                        screen(b"l", "Library books=2", "filter=Reading az=true")
                        screen(b"s", "az=false")
                        screen(b"2", "Home page=2 size=2 dark=true marks=1", "book=2")
                        screen(b"r", "Read page=2")
                        screen(b"b", "marks=0")  # same bookmark, removable
                        vm.stdin.write(b"q")
                        vm.stdin.flush()
                        self.assertEqual(vm.wait(timeout=10), 0)
                finally:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, previous)
                    if vm.poll() is None:
                        vm.kill()


if __name__ == "__main__":
    unittest.main()
