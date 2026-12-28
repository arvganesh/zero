"""Touch the ARM library, cold boot it, and check its local profile."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import persistence


class Catalog(unittest.TestCase):
    def test_search_keys(self):
        labels = amaro.room.library_metadata("L’été à Paris — Vol. 1", "García Márquez")
        self.assertTrue(labels.startswith("L’été à Paris — Vol. 1\0García Márquez\0".encode()))
        self.assertEqual(labels[1536-18:], b"ZEROFINDlete a paris vol 1\0garcia marquez\0")
        self.assertLessEqual(len(amaro.room.library_metadata("📖" * 220, "📕" * 240)) + 18, 2048)

    def test_edition_identity_and_atomic_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "A", root / "B"
            a.write_bytes(b"one")
            b.write_bytes(b"two")

            def attach(state, paths):
                for path in paths:
                    state.attach_book(path, [(0, b"INKROOM1" + struct.pack("<5H", 0, 0, 1, 1, 1))])
                return state.attach_shelf(b"INKSHLF2")[256:]

            with persistence.profile(root) as state:
                attach(state, [a, b, a])
                state.consume(b"ZEROLIB1 name 7 Beach reads\n")
                state.consume(b"ZEROLIB1 book 0 384\n")
                state.consume(b"ZEROLIB1 book 2 128\n")
                state.consume(b"ZEROLIB1 name 7 -")  # interrupted
                for bad in (b"book 3 0", b"book 1 512", b"book 0 1", b"name 8 New",
                            b"name 2 beach READs", b"name 7 bad\0", b"name 7 " + b"a"*25):
                    with self.assertRaises(ValueError):
                        state.consume(b"ZEROLIB1 " + bad + b"\n")

            a = a.rename(root / "Another")
            with persistence.profile(root) as state:
                data = attach(state, [b, a, a])
                self.assertEqual(data[:8], b"ZEROLIB1")
                self.assertEqual(data[176:200].rstrip(b"\0"), b"Beach reads")
                self.assertEqual(struct.unpack_from("<3H", data, 200), (0, 384, 128))
            with persistence.profile(root) as state:
                attach(state, [b])
                state.consume(b"ZEROLIB1 name 7 -\n")
                state.consume(b"ZEROLIB1 name 7 Travel\n")
            with persistence.profile(root) as state:
                self.assertEqual(struct.unpack_from("<2H", attach(state, [a, a]), 200), (256, 0))


class OrganizerTouch(unittest.TestCase):
    def test_library(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        self.ko = bool(os.environ.get("INKLAB_TEST_KO"))
        self.dest = amaro.OUT / "room-screens"
        self.dest.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            for reboot in (False, True):
                with persistence.profile(root) as state:
                    self.boot(root, state, reboot)

    def boot(self, root, state, reboot):
        folder = root / str(int(reboot))
        folder.mkdir()
        args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF,
                                  ko=self.ko, state=state)
        uart, guest = socket.socketpair()
        uart.settimeout(40)
        with uart, guest:
            fd = guest.fileno()
            args += ["-display", "none", "-chardev", f"socket,id=uart,fd={fd}",
                     "-serial", "chardev:uart", "-qmp", "stdio"]
            with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True) as vm:
                guest.close()
                with uart.makefile("rb") as console:
                    try:
                        self.exercise(vm, console, state, reboot)
                    finally:
                        if vm.poll() is None:
                            vm.kill()

    def exercise(self, vm, console, state, reboot):
        def qmp(name, **arguments):
            print(json.dumps(dict(execute=name, arguments=arguments)), file=vm.stdin, flush=True)
            while True:
                msg = json.loads(vm.stdout.readline())
                if "event" not in msg:
                    self.assertNotIn("error", msg)
                    return msg["return"]

        def expect(prefix, extra=""):
            for _ in range(48):
                line = console.readline()
                if state.consume(line) or line.startswith((b"PASS ", b"KO frame=")):
                    continue
                self.assertTrue(line.startswith(prefix.encode()), (prefix, line))
                self.assertIn(extra.encode(), line)
                return
            self.fail(prefix)

        def tap(x, y, prefix, extra=""):
            axes = [{"type": "abs", "data": {"axis": a, "value": v*32767//size}}
                    for a, v, size in (("x", x, 1272), ("y", y, 1696))]
            for down in (True, False):
                qmp("input-send-event", events=axes + [
                    {"type": "btn", "data": {"button": "left", "down": down}}])
            expect(prefix, extra)

        def shot(name):
            path = self.dest / ("library-" + name + ".png")
            qmp("screendump", filename=str(path), format="png")
            self.assertGreater(path.stat().st_size, 5000)

        def enter(text, panel):
            for char in text:
                for row, keys in enumerate(["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]):
                    if char in keys:
                        tap(696 - 60*len(keys) + 120*keys.index(char), 862 + row*134, panel)
                        break

        self.assertIn("QMP", json.loads(vm.stdout.readline()))
        qmp("qmp_capabilities")
        expect("ROOM Home")
        books = "ROOM Library books="
        collections = "ROOM Organize panel=Collections"
        search = "ROOM Organize panel=Search"
        name = "ROOM Organize panel=Name"
        tap(1074, 838, books+"3")
        if reboot:
            tap(492, 1595, books+"1", "scope=Favorites")
            tap(760, 1595, collections)
            tap(440, 498, books+"1", "scope=Collection(0)")
            tap(760, 1595, collections)
            tap(1140, 490, name)
            tap(150, 1390, name)
            enter("trip", name)
            tap(636, 1570, collections)
            self.assertEqual(state.get("catalog", {})["names"][0], "Trip")
            tap(1140, 490, name)
            tap(1110, 72, "ROOM Organize panel=Delete")
            tap(640, 1010, collections)
            tap(155, 75, books+"3")
            tap(1010, 1605, books+"1", "scope=History")
            shot("history")
            return

        tap(1155, 767, books+"3")
        tap(1155, 875, collections)
        tap(1000, 223, name)
        enter("weekend", name)
        tap(636, 1570, collections)
        shot("membership")
        tap(150, 68, books+"3")
        shot("all")
        tap(760, 1595, collections)
        shot("collections")
        tap(440, 498, books+"1", "scope=Collection(0)")
        tap(492, 1595, books+"1", "scope=Favorites")
        tap(270, 1595, books+"3", "scope=Library")
        tap(636, 66, search)
        enter("zero", search)
        tap(636, 1570, books+"3")
        tap(636, 66, search)
        tap(140, 1390, search)
        enter("zzz", search)
        tap(636, 1570, books+"0")
        tap(636, 1090, books+"3")
        tap(636, 66, search)
        enter("train", search)
        shot("search")
        tap(636, 1570, books+"1")
        shot("match")
        if self.ko:
            tap(440, 550, "KO opening book=2")
            expect("KO reading book=2")
            tap(95, 46, "ROOM Home")
        else:
            tap(440, 550, "ROOM Home", "book=2")
            tap(220, 490, "ROOM Read")
            tap(95, 72, "ROOM Home")


if __name__ == "__main__":
    unittest.main()
