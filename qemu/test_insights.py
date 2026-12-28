"""Zero reading log persistence and optional headless touch tests."""
from pathlib import Path
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import insights, persistence


class ReadingLog(unittest.TestCase):
    def test_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with persistence.profile(root) as state:
                state.ids = ["a", "b"]
                self.assertEqual(insights.loader(state, root), [])
                state.consume(b"ZEROLOG1 1 S 121 4 3 89\n")
                state.consume(b"ZEROLOG1 1 W 47 22 0 636166c3a9 2f7870\n")
                state.consume(b"ZEROLOG1 1 D 47")  # interrupted
                for bad in [b"1 S 1 2 2 4", b"1 W 48 1 1 61 -", b"2 D 47",
                            b"0 W 0 21 0 61 00", b"1 W 47 22 0 ff -", b"1 D -1"]:
                    with self.assertRaises(ValueError):
                        state.consume(b"ZEROLOG1 " + bad + b"\n")
            with persistence.profile(root) as state:
                state.ids = ["b", "a"]
                self.assertIn("addr=0x50280000", insights.loader(state, root)[1])
                data = (root / "reading.bin").read_bytes()
                self.assertEqual(data[insights.SIZE:], bytes(insights.SIZE))
                self.assertEqual(insights.HEADER.unpack_from(data), (121, 4, 3, 89))
                offset = insights.HEADER.size + 47 * insights.WORD.size
                page, known, n, m, term, xp = insights.WORD.unpack_from(data, offset)
                self.assertEqual((page, known, term[:n].decode(), xp[:m]), (22, 0, "café", b"/xp"))
                state.consume(b"ZEROLOG1 0 D 47\n")
                self.assertEqual(state.get("log:b", None)["words"], {})

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_touch(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp)
            for attempt in range(2):
                folder = root / str(attempt)
                folder.mkdir()
                with persistence.profile(root) as state:
                    args = amaro.reading_room(folder, amaro.LIVE_DTB, [amaro.DEMO_SHELF[0]],
                                              ko=True, state=state)
                    uart, guest = socket.socketpair()
                    uart.settimeout(50)
                    with uart, guest:
                        fd = guest.fileno()
                        args += ["-display", "none", "-chardev", f"socket,id=uart,fd={fd}",
                                 "-serial", "chardev:uart", "-qmp", "stdio"]
                        with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, text=True) as vm:
                            guest.close()
                            with uart.makefile("rb") as console:
                                try:
                                    self.touch(vm, uart, console, state, attempt)
                                finally:
                                    if vm.poll() is None:
                                        vm.kill()

    def touch(self, vm, uart, console, state, attempt):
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

        def expect(marker, key=b""):
            if key:
                uart.sendall(key)
            for _ in range(40):
                line = console.readline()
                self.assertTrue(line)
                state.consume(line)
                if marker in line:
                    return
            self.fail(marker)

        def shot(name):
            path = amaro.OUT / (name + ".png")
            qmp("screendump", filename=str(path), format="png")
            self.assertGreater(path.stat().st_size, 5000)

        def log():
            return state.get("log:" + state.ids[0], {})

        self.assertIn("QMP", json.loads(vm.stdout.readline()))
        qmp("qmp_capabilities")
        expect(b"ROOM Home")
        expect(b"KO reading book=1 ", b"r")
        if attempt == 0:
            tap(600, 50)
            expect(b"controls=1")
            shot("stats-controls")
            tap(495, 916)
            expect(b"controls=4")
            shot("stats-empty")
            tap(1100, 192)
            expect(b"controls=0")
            time.sleep(2.3)
            expect(b"POWER standby", b"z")
            # A sleep shorter than the periodic checkpoint must still save
            # the time spent reading before the screen went to sleep.
            self.assertGreaterEqual(log()["stats"][0], 2)
            expect(b"POWER resumed", b"z")
            tap(346, 340, 1.3)
            time.sleep(.7)
            shot("stats-hold")
            tap(910, 898)
            expect(b"ZEROLOG1 0 W")
            self.assertEqual(log()["words"]["0"][2], "ferry")
            self.assertTrue(log()["words"]["0"][3].startswith("2f"))
            expect(b"controls=0")
            time.sleep(.5)  # let KOReader close its selection menu
            expect(b"KO reading book=1 page=2 ", b"n")
            expect(b"controls=4", b"i")
            shot("stats-filled")
            self.assertEqual(log()["stats"][1:3], [1, 1])
            tap(950, 839)
            expect(b"ZEROLOG1 0 W")
            self.assertEqual(log()["words"]["0"][1], 1)
        else:
            expect(b"controls=4", b"i")
            shot("stats-restored")
            tap(160, 839)
            expect(b"KO reading book=1 page=1 ")
            expect(b"controls=4", b"i")
            tap(1154, 839)
            expect(b"controls=4")
            tap(1050, 839)
            expect(b"ZEROLOG1 0 D 0")
            self.assertFalse(log()["words"])
            expect(b"controls=4")
            before, pages, samples, timed = log()["stats"]
            tap(1100, 192)
            expect(b"controls=0")
            # Five short sleeps would yield a false pace sample if the
            # reader only rejected timer gaps longer than one second.
            for delay in [.45] * 5 + [1.25]:
                expect(b"POWER standby", b"z")
                time.sleep(delay)
                expect(b"POWER resumed", b"z")
            expect(b"KO reading book=1 page=2 ", b"n")
            seconds, turns, new_samples, new_timed = log()["stats"]
            self.assertLess(seconds - before, 2)
            self.assertEqual((turns, new_samples, new_timed), (pages + 1, samples, timed))
        expect(b"DONE micro", b"q")
        self.assertEqual(vm.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
