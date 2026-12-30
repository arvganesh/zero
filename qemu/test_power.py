"""Exercise ARM32 Reading Room standby against the AO5 devices and guest."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu.test_native_faults import reader_dtb


class PowerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.dtb = reader_dtb(cls.folder)
        cls.args = amaro.reading_room(cls.folder, cls.dtb, amaro.DEMO_SHELF)
        cls.args += ["-display", "none", "-qmp", "stdio", "-global",
                     "amaro-hwtcon.refresh-ns=100000000"]

    @contextmanager
    def boot(self, *extra, base=None, ram_shelf=False, offline=False, keys=b""):
        uart, guest = socket.socketpair()
        uart.settimeout(25)
        with uart, guest, uart.makefile("rb") as console:
            # With sleep-free icount, time can jump as soon as the UI waits.
            uart.sendall(keys)
            fd = guest.fileno()
            args = (base or self.args) + [*extra, "-chardev", f"socket,id=uart,fd={fd}",
                                "-serial", "chardev:uart"]
            with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True) as vm:
                guest.close()
                self.vm, self.uart, self.console = vm, uart, console
                try:
                    self.assertIn("QMP", json.loads(vm.stdout.readline()))
                    self.qmp("qmp_capabilities")
                    stages = ["PASS EL0", "PASS ARM32", "PASS AO5"]
                    if offline:
                        stages.append("WARN touch offline")
                    if ram_shelf:
                        stages.append("PASS RAM shelf records=")
                    else:
                        stages.insert(0, "PASS ROM")
                    for prefix in (*stages, "ROOM Home page=1"):
                        self.expect(prefix)
                    yield
                    self.expect("DONE micro")
                    self.assertEqual(vm.wait(timeout=5), 0)
                finally:
                    if vm.poll() is None:
                        vm.kill()

    def qmp(self, name, **arguments):
        print(json.dumps(dict(execute=name, arguments=arguments)),
              file=self.vm.stdin, flush=True)
        while True:
            msg = json.loads(self.vm.stdout.readline())
            if "event" not in msg:
                self.assertNotIn("error", msg)
                return msg["return"]

    def expect(self, prefix):
        for _ in range(12):
            line = self.console.readline().decode().strip()
            if line.startswith(prefix):
                return
            self.assertTrue(line.startswith("KO frame="), (line, prefix))
        self.fail(prefix)

    def frame(self, name):
        path = self.folder / (name + ".ppm")
        self.qmp("screendump", filename=str(path))
        rgb = path.read_bytes().split(b"\n", 3)[3]
        self.assertEqual(len(rgb), 1272 * 1696 * 3)
        self.assertLess(min(rgb), 128)
        return rgb

    def tap_right(self, x=27000, y=16000):
        for down in (True, False):
            self.qmp("input-send-event", events=[
                {"type": "abs", "data": {"axis": "x", "value": x}},
                {"type": "abs", "data": {"axis": "y", "value": y}},
                {"type": "btn", "data": {"button": "left", "down": down}},
            ])

    def test_touch_and_uart(self):
        with self.boot():
            self.uart.sendall(b"r")
            self.expect("ROOM Read page=1")
            first = self.frame("first")
            self.uart.sendall(b"z")
            self.expect("POWER standby key")
            cover = self.frame("standby")
            self.assertTrue(cover != first)
            self.tap_right()
            self.expect("POWER resumed")
            self.assertTrue(self.frame("resumed") == first)
            self.tap_right()
            self.expect("ROOM Read page=2")
            self.uart.sendall(b"l")
            self.expect("ROOM Library")
            shelf = self.frame("library")
            self.uart.sendall(b"z")
            self.expect("POWER standby key")
            self.assertTrue(self.frame("standby-library") == cover)
            self.uart.sendall(b"n")
            self.expect("POWER resumed")
            self.assertTrue(self.frame("resumed-library") == shelf)
            self.uart.sendall(b"q")

    def test_non_input_bytes_do_not_wake(self):
        with self.boot(keys=b"rz"):
            self.expect("ROOM Read page=1")
            self.expect("POWER standby key")
            before = self.frame("noisy-standby")
            # Include notices for other emulator profiles and stray UART bytes.
            self.uart.sendall(b"\x00\x01\x1e\x7f\x80\x81\xff}~")
            self.expect("POWER simulated Unknown")
            self.assertEqual(self.frame("ignored"), before)
            self.uart.sendall(b"nnq")
            self.expect("POWER resumed")
            self.expect("ROOM Read page=2")

    def test_taps_queued_behind_closed_redraw(self):
        with self.boot(keys=b"r{"):
            self.expect("ROOM Read page=1")
            self.expect("POWER standby cover")
            # The model takes 100 ms for the new supply label. A tap and
            # UART open can both be pending when input is unmasked again.
            self.uart.sendall(b"]")
            time.sleep(.02)
            self.tap_right()
            self.tap_right()
            self.uart.sendall(b"}")
            self.expect("POWER simulated Charging")
            self.expect("POWER resumed")
            time.sleep(.35)
            self.uart.sendall(b"~")
            self.expect("POWER simulated Unknown")
            self.tap_right()
            self.expect("ROOM Read page=2")
            self.uart.sendall(b"q")

    def test_failed_wake_drain_preserves_uart(self):
        with self.boot("-global", "amaro-touch.fault=nack", "-global", "amaro-touch.fault-on=3",
                       keys=b"r{"):
            self.expect("ROOM Read page=1")
            self.expect("POWER standby cover")
            self.uart.sendall(b"}")
            time.sleep(.02)
            self.tap_right()
            self.expect("WARN touch offline")
            self.expect("POWER resumed")
            self.uart.sendall(b"nq")
            self.expect("ROOM Read page=2")

    def test_charge_changes_do_not_wake(self):
        with self.boot():
            home = self.frame("awake")
            self.tap_right(15750, 1340)  # Home > Sleep
            self.expect("POWER standby touch")
            blank = self.frame("standby")
            states = {}
            for key, label in [(b"]", "Charging"), (b"]", "Charging"),
                               (b"!", "Charging paused"), (b"=", "Fully charged"),
                               (b"[", "On battery"), (b"~", "Unknown")]:
                self.uart.sendall(key)
                self.expect("POWER simulated " + label)
                pixels = self.frame("power")
                if label in states:
                    self.assertTrue(pixels == states[label])
                else:
                    self.assertTrue(pixels not in states.values())
                states[label] = pixels
                self.assertTrue(pixels[:1400*1272*3] == blank[:1400*1272*3])
            self.assertTrue(states["Unknown"] == blank)
            self.tap_right()
            self.expect("POWER resumed")
            self.assertTrue(self.frame("resumed") == home)
            self.uart.sendall(b"]z")
            self.expect("POWER simulated Charging")
            self.expect("POWER standby key")
            self.assertTrue(self.frame("charging") == states["Charging"])
            self.uart.sendall(b"nq")
            self.expect("POWER resumed")

    def test_ko_opening_deadline(self):
        # Keep Zero's real UI, but hold the companion's first reply until
        # standby. A sparse RAM file stands in for the paired simulator.
        directory = self.folder / "ko-opening"
        directory.mkdir()
        ram = directory / "ram"
        path = str(ram.absolute()).replace(",", ",,")
        memory = ["-object", f"memory-backend-file,id=memory,size=1G,mem-path={path},share=on",
                  "-machine", "memory-backend=memory"]
        with patch("qemu.ko.accelerate.prepare", return_value=([], memory)), \
             patch("qemu.ko.service.guest", return_value=[]):
            args = amaro.reading_room(directory, self.dtb, amaro.DEMO_SHELF, ko=True)
        # A no-action timer lets icount skip to 90 virtual seconds even
        # while the closed cover disables the guest's own polling timer.
        args += ["-icount", "shift=0,sleep=off", "-display", "none", "-qmp", "stdio",
                 "-action", "watchdog=none", "-global", "amaro-boot-deadline.timeout-ns=90000000000"]
        for closed in (True, False):
            with self.subTest(cover=closed), ram.open("w+b", buffering=0) as shared:
                shared.truncate(1 << 30)
                with self.boot(base=args, keys=b"r{" if closed else b"r"):
                    self.expect("KO opening book=1")
                    self.expect("POWER standby cover" if closed else "POWER standby idle")
                    deadline = time.monotonic() + 5
                    while not self.qmp("qom-get", path="/machine/boot-deadline", property="expirations"):
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.01)
                    # The same valid response in both cases. While asleep
                    # the UI cannot see a partial publication.
                    shared.seek(256 << 20)
                    words = list(struct.unpack("<50I", shared.read(200)))
                    self.assertEqual((words[1], words[49]), (1, 1))
                    words[0], words[2], words[5], words[28] = 1, 2, 1, 1
                    words[7:12] = [1, 0, 10, 24, 2]  # page, chapter, total, size, metadata
                    shared.seek(256 << 20)
                    shared.write(struct.pack("<50I", *words))
                    if closed:
                        self.uart.sendall(b"}q")
                        self.expect("POWER resumed")
                        self.expect("KO reading book=1 page=1 total=10 size=24")
                    else:
                        # 120 awake seconds before idle really did time out.
                        # A late reply cannot dismiss the retry screen.
                        self.uart.sendall(b"n")
                        self.expect("POWER resumed")
                        self.expect("POWER standby idle")
                        self.uart.sendall(b"nq")
                        self.expect("POWER resumed")

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko_idle_deadline(self):
        # Advance ARM32 idle time while the separate companion retains its
        # own clock. Standby should repeat even after a charging update.
        directory = self.folder / "ko"
        directory.mkdir()
        args = amaro.reading_room(directory, self.dtb, amaro.DEMO_SHELF, ko=True)
        if "memory-backend=memory" not in args:
            self.skipTest("Independent guest clocks require the paired simulator")
        with self.boot("-icount", "shift=0,sleep=off", "-display", "none",
                       "-qmp", "stdio", base=args):
            self.uart.sendall(b"r")
            self.expect("KO opening book=1")
            self.expect("KO frame=")
            self.expect("KO reading book=1 page=1 ")
            self.expect("POWER standby idle")
            self.uart.sendall(b"]")
            self.expect("POWER simulated Charging")
            self.uart.sendall(b"nn")
            self.expect("POWER resumed")
            self.expect("KO frame=")
            self.expect("KO reading book=1 page=2 ")
            self.expect("POWER standby idle")
            self.uart.sendall(b"pq")
            self.expect("POWER resumed")

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko_cancel(self):
        directory = self.folder / "ko-cancel"
        directory.mkdir()
        args = amaro.reading_room(directory, self.dtb, amaro.DEMO_SHELF, ko=True)
        with self.boot("-global", "amaro-touch.fault=bad-report", "-global", "amaro-touch.fault-on=4",
                       "-display", "none", "-qmp", "stdio", base=args):
            self.uart.sendall(b"r")
            self.expect("KO opening book=1")
            self.expect("KO reading book=1 page=1 ")
            # Observe the KOReader consumer, not just the producer. The
            # first contact ends in a cancellation. Only the next tap turns.
            path = directory / "mailbox"
            def snapshot():
                self.qmp("pmemsave", val=0x50000000, size=512, filename=str(path.absolute()))
                return struct.unpack("<128I", path.read_bytes())
            head = snapshot()[4]
            self.tap_right()
            deadline = time.monotonic() + 5
            while True:
                words = snapshot()
                if words[29] == words[4] == head + 2:
                    break
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)
            self.assertEqual(words[64 + ((head + 1) % 64)], 0x83000000)
            self.assertEqual(words[7], 1)
            self.tap_right()
            self.expect("KO reading book=1 page=2 ")
            self.uart.sendall(b"q")

    def test_offline_idle(self):
        with self.boot("-icount", "shift=0,sleep=off", "-global", "amaro-touch.fault=nack",
                       "-global", "amaro-touch.fault-on=1", offline=True):
            self.expect("POWER standby idle")
            self.uart.sendall(b"nr")
            self.expect("POWER resumed")
            self.expect("ROOM Read page=1")
            self.expect("POWER standby idle")
            self.uart.sendall(b"nq")
            self.expect("POWER resumed")

    def test_background_events_keep_idle_deadline(self):
        # The emulated 16550 normally accepts one byte per host poll. With
        # sleep=off, the clock can skip 120 seconds between those polls.
        # Enable its four-byte RX trigger for this test so all three reports
        # and the command can arrive together. FCR is register 2, stride 4.
        fifo = "loader,addr=0x11002008,data=0x41,data-len=4"
        trace = self.folder / "idle-timers"
        spec = "enable=arm_gt_cval_write,file=" + str(trace).replace(",", ",,")
        with self.boot("-icount", "shift=0,sleep=off", "-device", fifo,
                       "-trace", spec, keys=b"]}~r"):
            self.expect("POWER simulated Charging")
            self.expect("POWER simulated Unknown")
            self.expect("ROOM Read page=1")
            self.expect("POWER standby idle")
            self.uart.sendall(b"nq")
            self.expect("POWER resumed")
        # CNTV_CVAL is absolute. Ignore shorter service timers during
        # startup and the all-ones sentinel that disables the timer.
        hz = 13_000_000
        writes = re.findall(rb"gt_cval_write: timer 1 value 0x([0-9a-f]+)", trace.read_bytes())
        waits = [v for v in map(lambda s: int(s, 16), writes) if 120 * hz <= v < 121 * hz]
        self.assertGreaterEqual(len(waits), 5)
        self.assertLessEqual(max(waits[:4]) - min(waits[:4]), 4)
        # Opening a book takes at least one 100 ms refresh and restarts idle.
        self.assertGreaterEqual(waits[4] - waits[0], hz // 10)

    def test_idle_deadline(self):
        # Sleep-free icount skips ahead to the next virtual deadline while
        # all CPUs wait. The ordinary 120-second guest timer remains intact.
        with self.boot("-icount", "shift=0,sleep=off"):
            self.expect("POWER standby idle")
            # Queue a wake plus a command to avoid racing the next idle jump.
            self.uart.sendall(b"nr")
            self.expect("POWER resumed")
            self.expect("ROOM Read page=1")
            self.expect("POWER standby idle")
            self.uart.sendall(b"nq")
            self.expect("POWER resumed")

    def test_cover_close_before_queued_tap(self):
        trace = self.folder / "panel-irqs"
        spec = "enable=gicv3_icc_iar1_read,file=" + str(trace).replace(",", ",,")
        with self.boot("-trace", spec, keys=b"r"):
            self.expect("ROOM Read page=1 ")
            # Both writeback IRQs (204) precede the 100 ms panel scan.
            # Wait for them instead of guessing how long rendering takes.
            target = trace.read_bytes().count(b"value 0xcc\n") + 2
            self.uart.sendall(b"n")
            deadline = time.monotonic() + 10
            while trace.read_bytes().count(b"value 0xcc\n") < target:
                if time.monotonic() >= deadline:
                    self.fail("Page 2 did not reach panel writeback")
                time.sleep(.002)
            # The close byte must win over the tap queued behind it.
            self.uart.sendall(b"{")
            self.tap_right()
            self.expect("ROOM Read page=2 ")
            self.expect("POWER standby cover")
            self.uart.sendall(b"}")
            self.expect("POWER resumed")
            self.uart.sendall(b"q")


if __name__ == "__main__":
    unittest.main()
