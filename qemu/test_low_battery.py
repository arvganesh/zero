"""Inject deterministic charge words into a private, headless AO5 VM."""
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import battery, journal, persistence, test_power

DRAIN = battery.MAGIC | battery.DISCHARGING
CHARGE = battery.MAGIC | battery.CHARGING


class LowBattery(unittest.TestCase):
    boot = test_power.PowerTests.boot
    qmp = test_power.PowerTests.qmp
    tap_right = test_power.PowerTests.tap_right
    frame = test_power.PowerTests.frame

    @contextmanager
    def reader(self, ko=False, *, ram_shelf=False, confirmed=False):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            self.folder = Path(tmp)
            profile = (journal.profile(self.folder / "pairs", confirmed=True)
                       if confirmed else persistence.profile(self.folder))
            with profile as self.state:
                self.args = amaro.reading_room(self.folder, amaro.LIVE_DTB,
                                               [amaro.DEMO_SHELF[0]], ko=ko, state=self.state,
                                               ram_shelf=ram_shelf)
                self.args += ["-display", "none", "-qmp", "stdio"]
                ram = "ram" if confirmed or "memory-backend=memory" in self.args else "gauge-ram"
                commits = self.state.confirmations(self.args, self.folder) if confirmed else nullcontext()
                with (patch.object(sys, "platform", "darwin"),
                      patch.object(battery, "sample", return_value=0),
                      commits, battery.monitor(self.args, self.folder, interval=600),
                      (self.folder / ram).open("r+b", buffering=0) as self.memory,
                      self.boot(ram_shelf=ram_shelf)):
                    yield

    def set_level(self, value):
        self.memory.seek(battery.OFFSET)
        self.assertEqual(self.memory.write(struct.pack("<I", value)), 4)

    def expect(self, prefix, key=b""):
        if key:
            self.uart.sendall(key)
        for _ in range(60):
            line = self.console.readline()
            self.assertTrue(line, prefix)
            if self.state.consume(line):
                continue
            if line.startswith(prefix.encode()):
                return line
            self.assertTrue(line.startswith(b"KO frame="), (line, prefix))
        self.fail(prefix)

    def test_diskless_display_and_power(self):
        with self.reader():
            reference = self.frame("home")
            self.expect("ROOM Read page=1 ", b"r")
            page = self.frame("read")
            self.uart.sendall(b"q")
        with self.reader(ram_shelf=True):
            self.assertTrue(reference == self.frame("home"))
            self.expect("ROOM Read page=1 ", b"r")
            self.assertTrue(page == self.frame("read"))
            self.set_level(DRAIN | 5)
            self.tap_right()
            self.expect("POWER standby low-battery")
            self.assertTrue(page != self.frame("standby"))
            self.tap_right()
            self.expect("POWER resumed")
            self.assertTrue(page == self.frame("resumed"))
            self.tap_right()
            self.expect("ROOM Read page=2 ")
            self.assertEqual(self.state.get(self.state.ids[0], [])[0], 2)
            self.uart.sendall(b"q")

    def test_confirmed_save_across_critical_warning(self):
        with self.reader(ram_shelf=True, confirmed=True):
            self.uart.sendall(b"r")
            pending = self.console.readline(2048)
            self.assertTrue(pending.startswith(b"ZEROJNL2 1 0 "))
            self.set_level(DRAIN | 4)
            self.uart.sendall(b"n")
            self.assertTrue(self.state.consume(pending))
            self.expect("ROOM Read page=1 ")
            self.expect("POWER standby low-battery")
            self.assertEqual(self.state.sequence, 1)
            self.set_level(CHARGE | 4)
            self.expect("POWER simulated Charging", b"]")
            self.expect("POWER resumed", b"n")
            self.assertEqual(self.state.sequence, 1)
            self.expect("ROOM Read page=2 ", b"n")
            self.assertEqual(self.state.sequence, 2)
            key = journal.key_for(self.state.ids[0])
            slots = [self.folder / "pairs" / journal.block_name(key, n) for n in (0, 1)]
            saved = [p.read_bytes() for p in slots]
            self.assertEqual(struct.unpack_from("<H", saved[1], 48), (2,))
            # A delayed reply to the *previous* save cannot approve the
            # next one. Inject it after the guest clears its shared word.
            self.uart.sendall(b"b")
            self.assertTrue(self.console.readline(2048).startswith(b"ZEROJNL2 3 0 "))
            self.memory.seek(battery.OFFSET + journal.ACK_OFFSET)
            self.assertEqual(self.memory.write(struct.pack("<I", 2)), 4)
            self.expect("JOURNAL unconfirmed book=1 reason=sequence")
            self.expect("ROOM Read page=2 ")
            self.expect("ROOM Read page=3 ", b"n")
            self.assertEqual([p.read_bytes() for p in slots], saved)
            self.assertEqual(self.state.sequence, 2)
            self.uart.sendall(b"q")

    def test_native(self):
        with self.reader():
            self.expect("ROOM Read page=1 ", b"r")
            # Invalid, contradictory and paused samples cannot arm a warning.
            for value in (0, 2, battery.MAGIC | 2, DRAIN | 101, DRAIN | battery.CHARGING,
                          CHARGE | 2, DRAIN | 6):
                self.set_level(value)
                self.expect("ROOM Read page=2 ", b"n")
                self.expect("ROOM Read page=1 ", b"p")
            self.expect("ROOM Read page=1 ", b"b")
            before = self.frame("before")
            saved = self.state.get(self.state.ids[0], None)
            self.assertEqual(saved[3], 1)
            self.set_level(DRAIN | 5)
            self.tap_right()
            self.expect("POWER standby low-battery")
            cover = self.frame("low")
            self.assertTrue(cover != before)
            self.assertEqual(self.state.get(self.state.ids[0], None), saved)
            # A status event may repaint, but never acts as a wake press.
            self.expect("POWER simulated Charging", b"]")
            self.expect("POWER simulated Unknown", b"~")
            self.tap_right()
            self.expect("POWER resumed")
            self.assertTrue(self.frame("after") == before)
            self.tap_right()
            self.expect("ROOM Read page=2 ")
            # Hysteresis, unavailable data and repeated low values.
            for value in (DRAIN | 7, 0, DRAIN | 4, battery.MAGIC | 1):
                self.set_level(value)
                self.expect("ROOM Read page=1 ", b"p")
                self.expect("ROOM Read page=2 ", b"n")
            # Both recovery paths must allow a later critical warning.
            for recovery in (CHARGE | 1, DRAIN | 8):
                self.set_level(recovery)
                self.expect("ROOM Read page=1 ", b"p")
                self.set_level(DRAIN)
                self.expect("POWER standby low-battery", b"n")
                self.expect("POWER resumed", b"n")
                self.expect("ROOM Read page=2 ", b"n")
            self.set_level(CHARGE)
            self.expect("ROOM Read page=1 ", b"p")
            self.set_level(DRAIN | 1)
            self.uart.sendall(b"q")  # quit remains available

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko_checkpoint(self):
        with self.reader(ko=True):
            self.expect("KO opening book=1", b"r")
            self.expect("KO reading book=1 page=1 ")
            self.set_level(DRAIN | 3)
            time.sleep(1.3)  # Poll ticks must not initiate standby.
            self.expect("POWER standby low-battery", b"n")
            key = self.state.ids[0]
            self.assertGreaterEqual(self.state.get("log:" + key, {})["stats"][0], 1)
            self.assertEqual(self.state.get("ko:" + key, [])[0], 1)
            self.expect("POWER resumed", b"n")
            self.expect("KO reading book=1 page=2 ", b"n")
            self.assertEqual(self.state.get("ko:" + key, [])[0], 2)
            self.uart.sendall(b"q")


if __name__ == "__main__":
    unittest.main()
