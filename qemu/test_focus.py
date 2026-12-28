"""Check reading controls, page-turn gestures and real KOReader viewport resizing."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import persistence


class Focus(unittest.TestCase):
    def test_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            with persistence.profile(Path(tmp)) as state:
                self.assertEqual(state.focus, 0)
                for flags in (0, 1, 2, 6, 21, 42):
                    self.assertTrue(state.consume(f"ZEROFOCUS1 {flags}\n".encode()))
                    self.assertEqual(state.focus, flags)
                for invalid in ("", "-1", "3", "12", "48", "64", "256", "2 3"):
                    with self.assertRaises(ValueError):
                        state.consume(f"ZEROFOCUS1 {invalid}\n".encode())
                self.assertTrue(state.consume(b"ZEROFOCUS1 1"))
            with persistence.profile(Path(tmp)) as state:
                self.assertEqual(state.focus, 42)

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_focus(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            for attempt in range(2):
                with persistence.profile(Path(tmp)) as state:
                    folder = Path(tmp) / str(attempt)
                    folder.mkdir()
                    args = amaro.reading_room(folder, amaro.LIVE_DTB, [amaro.DEMO_SHELF[0]],
                                              ko=True, state=state)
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
                                    self.exercise(vm, uart, console, state, attempt)
                                finally:
                                    if vm.poll() is None:
                                        vm.kill()

    def exercise(self, vm, uart, console, state, restart):
        def qmp(name, **arguments):
            print(json.dumps(dict(execute=name, arguments=arguments)), file=vm.stdin, flush=True)
            while True:
                msg = json.loads(vm.stdout.readline())
                if "event" not in msg:
                    self.assertNotIn("error", msg)
                    return msg["return"]

        def touch(x, y, end=None, hold=0):
            def packet(x, down=None):
                events = [{"type": "abs", "data": {"axis": a, "value": v*32767//dim}}
                          for a, v, dim in (("x", x, 1272), ("y", y, 1696))]
                if down is not None:
                    events.append({"type": "btn", "data": {"button": "left", "down": down}})
                qmp("input-send-event", events=events)
            packet(x, True)
            if hold:
                time.sleep(hold)
            if end:
                for i in range(1, 6):
                    time.sleep(0.025)
                    packet(x + i*(end-x)//5)
            packet(end or x, False)

        def see(*patterns):
            for _ in range(100):
                line = console.readline()
                self.assertTrue(line, "Guest exited")
                if state.consume(line):
                    continue
                line = line.decode().strip()
                print(line, flush=True)
                if all(key in line for key in patterns):
                    return
            self.fail(patterns)

        def shot(name):
            dest = amaro.OUT / "room-screens"
            dest.mkdir(exist_ok=True)
            qmp("screendump", filename=str(dest / (name + ".png")), format="png")

        self.assertIn("QMP", json.loads(vm.stdout.readline()))
        qmp("qmp_capabilities")
        see("ROOM Home")
        uart.sendall(b"r")
        if restart:
            see("focus=22 full=1 bar=0")
            see("KO reading book=1 page=3 ")
            uart.sendall(b"u")
            see("controls=3")
            touch(445, 1150)
            see("focus=20 full=0 bar=1")
            return
        see("KO reading book=1 page=1 ")
        touch(601, 45)
        see("controls=1")
        touch(221, 1030)
        see("controls=2")
        touch(800, 1010)
        see("controls=3")
        touch(750, 1150)
        see("focus=1 full=1")
        touch(750, 1295)
        see("focus=5")
        touch(750, 1440)
        see("focus=21")
        shot("zero-focus")
        touch(1096, 1010)
        see("controls=0", "focus=21 full=1 bar=1")
        see("controls=0", "focus=21 full=1 bar=0")
        shot("zero-full")
        touch(190, 830)
        see("KO reading book=1 page=2 ")
        touch(325, 820, 980)
        see("KO reading book=1 page=3 ")
        touch(64, 45)
        see("controls=1")
        uart.sendall(b"u")
        see("controls=3")
        touch(1050, 1150)
        see("focus=22")
        touch(1050, 1295)
        see("focus=26")
        touch(1050, 1440)
        see("focus=42")
        touch(1096, 1010)
        see("controls=0", "focus=42 full=1 bar=0")
        touch(190, 830)
        time.sleep(0.45)
        touch(325, 820, 980)
        time.sleep(0.45)
        # The restart check below also verifies neither input turned a page.
        uart.sendall(b"u")
        see("controls=3")
        touch(750, 1295)
        see("focus=38")
        touch(750, 1440)
        see("focus=22")
        touch(1096, 1010)
        see("controls=0", "focus=22 full=1 bar=0")
        self.assertEqual(state.focus, 22)


if __name__ == "__main__":
    unittest.main()
