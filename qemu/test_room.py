"""Exercise touch, book navigation and real QEMU scanout from the ARM guest."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import os
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu.test_native_faults import reader_dtb


class ReadingRoom(unittest.TestCase):
    def test_ink_pixels(self):
        # The freestanding micro binary has no host test target. Compile the
        # drawing module alone with the real page geometry and font atlas.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            atlas, _ = amaro.room.fonts(root)
            env = dict(os.environ, CARGO_TARGET_DIR=tmp, INKLAB_ATLAS=str(atlas))
            subprocess.run(["cargo", "build", "--locked", "-p", "inklab", "--lib",
                            "--features", "amaro"], env=env, check=True)
            exe = root / "ink-tests"
            subprocess.run(["rustc", "--edition=2024", "--test", "-O", "-Dwarnings",
                            "src/bin/room_ink.rs", "-L", f"dependency={root}/debug/deps",
                            "--extern", f"inklab={root}/debug/libinklab.rlib", "-o", exe],
                           env=env, check=True)
            subprocess.run([exe], check=True)

    def test_navigation(self):
        self.launch(False)

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_koreader(self):
        self.launch(True)

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_epub_tools(self):
        self.launch(True, tools=True)

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_cold_cover(self):
        self.launch(True, cold_cover=True)

    def test_plugin_modes_and_dictionary(self):
        from qemu.ko import service
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "mail.so").write_bytes(b"")
            files = [(f"app/plugins/{name}.koplugin/main.lua", b"ok", 0o100644)
                     for name in ("gestures", "statistics", "wallabag")]
            ifo = folder / "test.ifo"
            ifo.touch()
            with self.assertRaises(ValueError):
                service.dictionary_files(ifo)
            for ext in (".idx", ".dict.dz"):
                ifo.with_suffix(ext).touch()
            for mode in (False, True):
                with patch.object(service, "runtime_files", return_value=files):
                    service.archive([amaro.DEMO_SHELF[0]], folder, dictionary=ifo, all_plugins=mode)
                data = (folder / "init.cpio").read_bytes()
                self.assertIn(b"gestures.koplugin/main.lua", data)
                self.assertIn(b"statistics.koplugin/main.lua", data)
                self.assertEqual(b"wallabag.koplugin/main.lua" in data, mode)
                self.assertIn(b"dict/local.dict.dz", data)
                self.assertNotIn(b"books/1.zero.json", data)

    def test_picker_and_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            picker = amaro.picker_binary(folder)
            paths = ['Short "stories".epub', 'Éditions/Books 2.epub']
            with patch.object(amaro, "picker_binary", return_value=picker), patch.object(
                    subprocess, "check_output", side_effect=[json.dumps(paths).encode(), b"[]"]):
                self.assertEqual(amaro.pick_books(folder), list(map(Path, paths)))
                self.assertEqual(amaro.pick_books(folder), [])
            # Exercise archive extraction and the Mac thumbnail decoder using
            # a local PNG as an EPUB3 cover, alongside a coverless edition.
            other = folder / "jacket.epub"
            png = Path("docs/room/reading.png").read_bytes()
            with ZipFile(amaro.DEMO_SHELF[0]) as src, ZipFile(other, "w") as out:
                for entry in src.infolist():
                    data = src.read(entry)
                    if entry.filename == "book.opf":
                        data = data.replace(b"<manifest>", b'<manifest><item id="cover" href="art.png" '
                                            b'media-type="image/png" properties="cover-image"/>')
                    out.writestr(entry, data)
                out.writestr("art.png", png)
            self.assertEqual([len(amaro.room.publication(path)[2]) for path in amaro.DEMO_SHELF], [8, 4, 4])
            self.assertEqual(amaro.room.publication(other)[3], png)
            tool = amaro.room.cover_tool(folder)
            art = subprocess.check_output([tool, "27"], input=png)
            self.assertEqual(len(art), 55296)
            self.assertNotEqual(art, subprocess.check_output([tool, "27"], input=b""))
            self.assertEqual(art, subprocess.check_output([tool, "127"], input=png))

    def test_pagination(self):
        self.launch(False, many=True)

    def launch(self, ko, many=False, tools=False, cold_cover=False):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        dest = amaro.OUT / "room-screens"
        dest.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            folder = Path(tmp)
            notes = folder / "highlights.json"
            notes.write_text(json.dumps({"title": "The Crossing", "entries": [
                {"text": "A little farther on, the track divided.", "note": "The path to the lighthouse."}]}))
            books = amaro.DEMO_SHELF * (2 if many else 1)
            args = amaro.reading_room(folder, reader_dtb(folder), books, notes, ko)
            uart, guest = socket.socketpair()
            uart.settimeout(32)
            with uart, guest:
                fd = guest.fileno()
                args += ["-display", "none", "-chardev", f"socket,id=uart,fd={fd}",
                         "-serial", "chardev:uart", "-qmp", "stdio"]
                with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True) as vm:
                    guest.close()
                    with uart.makefile("rb") as console:
                        try:
                            self.exercise(vm, uart, console, dest, ko, many, tools, cold_cover,
                                          folder / "ram" if "memory-backend=memory" in args else None)
                        finally:
                            if vm.poll() is None:
                                vm.kill()

    def exercise(self, vm, uart, console, dest, ko, many, tools, cold_cover, ram):
        def paused(expected):
            if not ram:
                return
            with ram.open("rb", buffering=0) as memory:
                for _ in range(100):
                    memory.seek((256 << 20) + 49 * 4)
                    if memory.read(8) == bytes([int(expected), 0, 0, 0]) * 2:
                        return
                    time.sleep(.02)
            self.fail(f"Companion QMP did not acknowledge paused={expected}")

        def qmp(name, **arguments):
            print(json.dumps(dict(execute=name, arguments=arguments)), file=vm.stdin, flush=True)
            while True:
                msg = json.loads(vm.stdout.readline())
                if "event" not in msg:
                    self.assertNotIn("error", msg)
                    return msg["return"]

        def tap(x, y, hold=0):
            coords = [{"type": "abs", "data": {"axis": a, "value": v*32767//dim}}
                      for a, v, dim in (("x", x, 1272), ("y", y, 1696))]
            for down in (True, False):
                if not down and hold:
                    time.sleep(hold)
                qmp("input-send-event", events=coords + [
                    {"type": "btn", "data": {"button": "left", "down": down}}])

        def scanout():
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                path = Path(tmp) / "frame.ppm"
                qmp("screendump", filename=str(path), format="ppm")
                fmt, size, depth, rgb = path.read_bytes().split(b"\n", 3)
            self.assertEqual((fmt, size, depth), (b"P6", b"1272 1696", b"255"))
            self.assertEqual(len(rgb), 1272 * 1696 * 3)
            return rgb

        def chapter_caption(x, y, width):
            # Read scanout in a region occupied only by the Lua caption.
            # A missing module or a VM error leaves this area uniformly blank.
            rgb = scanout()
            crop = b"".join(rgb[3*(r*1272+x):3*(r*1272+x+width)] for r in range(y, y+35))
            self.assertGreater(max(crop) - min(crop), 100, "missing chapter caption")
            return crop

        def see(screen, page, filename, extra=""):
            line = console.readline().decode().strip()
            print(line, flush=True)
            self.assertTrue(line.startswith(f"ROOM {screen} page={page} "))
            self.assertIn(extra, line)
            self.assertIn("clips=1", line)
            path = dest / (filename + ".png")
            qmp("screendump", filename=str(path), format="png")
            self.assertGreater(path.stat().st_size, 5000)
            return path.read_bytes()

        self.assertIn("QMP", json.loads(vm.stdout.readline()))
        qmp("qmp_capabilities")
        for prefix in ["PASS ROM", "PASS EL0", "PASS ARM32", "PASS AO5"]:
            line = console.readline().decode().strip()
            print(line, flush=True)
            self.assertTrue(line.startswith(prefix))
        see("Home", 1, "many-home" if many else "ko-home" if ko else "home")
        def wait_for(prefix):
            for _ in range(40):
                line = console.readline().decode().strip()
                print(line,flush=True)
                if line.startswith(prefix):
                    return line
                self.assertTrue(line.startswith("KO frame="), line)
            self.fail(prefix)

        def shot(name):
            path = dest / (name + ".png")
            qmp("screendump", filename=str(path), format="png")
            return path.read_bytes()

        def timing(action, start, limit):
            elapsed = time.monotonic() - start
            print(f"{action} {elapsed*1000:.0f} ms", flush=True)
            if os.getenv("ZERO_CHECK_LATENCY") == "1":
                self.assertLess(elapsed, limit, action)

        def launch_ko(book, page=1):
            tap(220,497)
            wait_for(f"KO opening book={book}")
            wait_for(f"KO reading book={book} page={page}")
            return shot(f"ko-book{book}" if page==1 else "ko-restored")

        if many:
            tap(1080, 846)
            wait_for("ROOM Library books=6 first=1")
            tap(1164, 1588)
            wait_for("ROOM Library books=6 first=5")
            tap(404, 779)
            self.assertIn("book=6", wait_for("ROOM Home page=1"))
            tap(914, 68)
            wait_for("ROOM Library books=6 first=1 active=6")
            tap(1090, 62)
            self.assertIn("az=true", wait_for("ROOM Library books=6 first=1"))
            tap(404, 551)
            self.assertIn("book=1", wait_for("ROOM Home page=1"))
            uart.sendall(b"q")
            wait_for("DONE micro")
            self.assertEqual(vm.wait(timeout=5), 0)
            return

        if cold_cover:
            # Home prepares book 1. Choose a different edition on the first
            # tap, then verify the page accepts an immediate turn.
            start = time.monotonic()
            tap(633, 1110)
            wait_for("KO opening book=2")
            wait_for("KO reading book=2 page=1")
            timing("Cold second cover", start, 1.0)
            first = shot("zero-cold-cover")
            tap(1040, 857)
            wait_for("KO reading book=2 page=2")
            self.assertNotEqual(first, shot("zero-cold-turned"))
            uart.sendall(b"q")
            self.assertEqual(vm.wait(timeout=5), 0)
            return

        if tools:
            start = time.monotonic()
            first = launch_ko(1)
            timing("Immediate open", start, 1.0)
            tap(95, 46)
            wait_for("ROOM Home")
            start = time.monotonic()
            tap(220, 497)
            wait_for("KO opening book=1")
            wait_for("KO reading book=1 page=1")
            timing("Warm open", start, 0.2)
            self.assertEqual(first, shot("zero-reopened"))

            def frame(pattern):
                for _ in range(60):
                    line = console.readline().decode().strip()
                    self.assertTrue(line.startswith(("KO frame=", "KO reading")), line)
                    if pattern in line:
                        print(line, flush=True)
                        return
                self.fail(pattern)

            def check(x, y, pattern):
                start = time.monotonic()
                tap(x, y)
                frame(pattern)
                print(f"{pattern} {(time.monotonic()-start)*1000:.0f} ms", flush=True)

            check(600, 50, "controls=1")
            check(220, 1030, "controls=2")
            self.assertNotEqual(first, shot("zero-layout"))
            # A burst of changes can arrive while CRE is reflowing the page.
            for x, y in [(650,1150), (865,1295), (865,1440), (865,1585)]:
                tap(x, y, .065)
            frame("layout=2,120,30,14")
            time.sleep(.3)
            self.assertNotEqual(first, shot("zero-reflow"))
            check(90, 1010, "controls=1")
            check(490, 1030, "controls=0")
            time.sleep(.8)
            keyboard = shot("zero-search")
            for x, y in [(760,1490), (65,1352), (695,1215)]:  # bay
                tap(x,y,.075)
                time.sleep(.15)
            time.sleep(.4)
            self.assertNotEqual(keyboard, shot("zero-query"))
            tap(495,800,.075)
            time.sleep(1.5)
            self.assertNotEqual(keyboard, shot("zero-results"))
            chapter_caption(350, 130, 690)  # Result text in the first row
            tap(1214, 148)
            time.sleep(.6)
            check(600, 50, "controls=1")
            tap(205, 1610)
            frame("saved=1 marked=1")
            uart.sendall(b"b")
            frame("saved=0 marked=0")
            uart.sendall(b"q")
            self.assertEqual(vm.wait(timeout=5), 0)
            return
        if ko:
            first = launch_ko(1)
            tap(590,46)
            self.assertIn("controls=1",wait_for("KO frame="))
            controls = shot("zero-controls")
            self.assertNotEqual(first,controls)
            tap(760, 916)
            wait_for("POWER standby touch")
            paused(True)
            sleeping = shot("ko-sleep")
            uart.sendall(b"]")
            wait_for("POWER simulated Charging")
            self.assertNotEqual(sleeping, shot("zero-charging"))
            uart.sendall(b"~")
            wait_for("POWER simulated Unknown")
            self.assertEqual(sleeping, shot("ko-unplugged"))
            paused(True)
            tap(1040,857)
            wait_for("POWER resumed")
            paused(False)
            self.assertEqual(controls, shot("ko-restored-controls"))
            tap(1000,1425)
            self.assertIn("dark=1",wait_for("KO frame="))
            self.assertNotEqual(first,shot("zero-night"))
            uart.sendall(b"d")
            self.assertIn("dark=0",wait_for("KO frame="))
            self.assertEqual(first,shot("zero-day"))
            uart.sendall(b"z")
            wait_for("POWER standby key")
            paused(True)
            self.assertNotEqual(shot("ko-standby"), first)
            uart.sendall(b"n")
            wait_for("POWER resumed")
            paused(False)
            self.assertEqual(shot("ko-awake"), first)
            time.sleep(0.45)  # Separate taps beyond the double-tap interval.
            tap(1040,857)
            wait_for("KO reading book=1 page=2")
            second = shot("ko-page2")
            chapter_caption(840, 30, 370)
            self.assertNotEqual(first, second)
            time.sleep(0.45)  # Separate taps beyond the double-tap interval.
            tap(1040,857)
            wait_for("KO reading book=1 page=3")
            third = shot("ko-page3")
            self.assertNotIn(third, [first, second])
            tap(636,140)
            wait_for("KO frame=")
            self.assertNotEqual(third, shot("ko-menu"))
            tap(105,46)
            wait_for("ROOM Home page=1")
            tap(913,71)
            wait_for("ROOM Library books=3")
            shot("ko-library")
            start = time.monotonic()
            tap(426,790)
            wait_for("KO opening book=2")
            wait_for("KO reading book=2 page=1")
            timing("Library switch", start, 0.2)
            self.assertNotEqual(shot("ko-book2"),first)
            tap(105,46)
            wait_for("ROOM Home page=1")
            shot("ko-other-home")
            # Recent cover 2 now points to the first book. Reopen it in the
            # same reader and verify the same page without another engine tap.
            start = time.monotonic()
            tap(633,1110)
            wait_for("KO opening book=1")
            wait_for("KO reading book=1 page=3")
            timing("Cover switch", start, 0.2)
            self.assertTrue(shot("ko-restored") == third, "KOReader did not restore page 3")
            uart.sendall(b"p")
            wait_for("KO reading book=1 page=2")
            uart.sendall(b"n")
            wait_for("KO reading book=1 page=3")
            tap(590,46)
            self.assertIn("controls=1",wait_for("KO frame="))
            tap(82,1171)
            wait_for("KO reading book=1 page=1")
            tap(590,46)
            self.assertIn("controls=1",wait_for("KO frame="))
            tap(1035,1275)
            wait_for("KO reading book=1 page=3")
            tap(590,46)
            self.assertIn("controls=1",wait_for("KO frame="))
            tap(228,1275)
            wait_for("KO reading book=1 page=1")
            tap(590,46)
            self.assertIn("controls=1",wait_for("KO frame="))
            tap(750,1610)
            wait_for("ROOM Read page=1")
            uart.sendall(b"h")
            wait_for("ROOM Home page=1")
            uart.sendall(b"q")
            wait_for("DONE micro")
            self.assertEqual(vm.wait(timeout=5), 0)
            return

        tap(1074, 838)
        wait_for("ROOM Library books=3")
        tap(636, 375)
        self.assertIn("filter=Reading", wait_for("ROOM Library books=0"))
        shot("empty")
        tap(638, 1100)
        wait_for("ROOM Library books=3")
        tap(140, 69)
        wait_for("ROOM Home page=1")
        tap(229, 504)
        page = see("Read", 1, "reading")
        first_caption = chapter_caption(446, 1625, 380)
        tap(1050, 850)
        self.assertNotEqual(see("Read", 2, "second"), page)
        tap(1174, 76)
        see("Read", 2, "marked", "marks=1")
        tap(1005, 75)
        see("Type", 2, "type")
        tap(1000, 510)
        see("Type", 3, "large", "size=2")
        tap(630, 1366)
        see("Read", 3, "large-reading")
        # In this fixture the second chapter grows from one to two pages.
        self.assertNotEqual(chapter_caption(446, 1625, 380), first_caption)
        tap(92, 74)
        see("Home", 3, "resume")
        tap(913, 71)
        wait_for("ROOM Library books=3 first=1 active=1")
        shot("library")
        tap(633, 371)
        self.assertIn("filter=Reading", wait_for("ROOM Library books=1"))
        tap(998, 370)
        self.assertIn("filter=Unread", wait_for("ROOM Library books=2"))
        tap(260, 369)
        wait_for("ROOM Library books=3")
        tap(426, 790)
        self.assertIn("marks=0 clips=0 book=2", wait_for("ROOM Home page=1"))
        shot("other-home")
        # Check full-size jackets on Home and half-size thumbnails in Library.
        # Compare every channel of the actual scanout, independent of local fonts.
        invert = bytes(range(255, -1, -1))
        expected = scanout().translate(invert)
        uart.sendall(b"d")
        self.assertIn("dark=true", wait_for("ROOM Home page=1"))
        self.assertTrue(scanout() == expected, "dark Home changed cover or UI pixels")
        uart.sendall(b"l")
        wait_for("ROOM Library books=3 first=1 active=2")
        expected = scanout().translate(invert)
        uart.sendall(b"h")
        self.assertIn("dark=true", wait_for("ROOM Home page=1"))
        uart.sendall(b"d")
        self.assertIn("dark=false", wait_for("ROOM Home page=1"))
        tap(914, 68)
        wait_for("ROOM Library books=3 first=1 active=2")
        self.assertTrue(scanout() == expected, "dark Library changed thumbnail or UI pixels")
        tap(404, 790)
        see("Home", 3, "reopened", "marks=1")
        tap(1031, 1094)
        self.assertIn("book=3", wait_for("ROOM Read page=1"))
        shot("windfall")
        tap(92, 74)
        self.assertIn("book=3", wait_for("ROOM Home page=1"))
        tap(625, 1094)
        self.assertTrue("marks=1 clips=1 book=1" in wait_for("ROOM Read page=3"))
        tap(92, 74)
        wait_for("ROOM Home page=3")
        tap(1040, 1570)
        see("Notebook", 3, "notebook")
        tap(430, 540)
        see("Clip", 3, "clip")
        tap(620, 1375)
        see("Read", 3, "jump")
        tap(251, 72)
        see("Contents", 3, "contents")
        tap(427, 392)
        see("Read", 1, "first")
        expected = scanout().translate(invert)
        uart.sendall(b"d")
        see("Read", 1, "dark", "dark=true")
        self.assertTrue(scanout() == expected, "dark reading changed page pixels")
        uart.sendall(b"q")
        self.assertEqual(console.readline().strip(), b"DONE micro")
        self.assertEqual(vm.wait(timeout=5), 0)


if __name__ == "__main__":
    unittest.main()
