"""Headless logical cover edges on both ARM32 reader paths."""
import os
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu import test_low_battery as low


class Cover(unittest.TestCase):
    # Reuse the isolated profile, QMP panel and synthetic battery fixture.
    boot = low.LowBattery.boot
    qmp = low.LowBattery.qmp
    tap_right = low.LowBattery.tap_right
    frame = low.LowBattery.frame
    reader = low.LowBattery.reader
    set_level = low.LowBattery.set_level
    expect = low.LowBattery.expect

    def exercise_closed(self):
        before = self.frame("before")
        self.expect("POWER standby cover", b"{")
        asleep = self.frame("closed")
        self.assertTrue(asleep != before)
        self.tap_right()
        self.tap_right(x=3221)  # a touch near x=125 is not an ASCII open edge
        # Supply markers synchronize the input stream. A stray wake or
        # nested standby would appear before these markers and fail expect.
        self.expect("POWER simulated Charging", b"{{n?zq]")
        self.assertTrue(asleep != self.frame("charging"))
        self.expect("POWER simulated Unknown", b"~")
        self.assertTrue(asleep == self.frame("closed-again"))
        self.expect("POWER resumed", b"}}")
        self.assertTrue(before == self.frame("restored"))

    def test_native(self):
        with self.reader(ram_shelf=True):
            self.expect("ROOM Read page=1 ", b"}}r")
            self.exercise_closed()
            self.tap_right()
            self.expect("ROOM Read page=2 ")
            self.assertEqual(self.state.get(self.state.ids[0], [])[0], 2)
            self.uart.sendall(b"q")

    def test_manually_asleep(self):
        with self.reader():
            before = self.frame("home")
            self.expect("POWER standby key", b"z")
            normal = self.frame("manual")
            self.expect("POWER simulated Unknown", b"}}~")
            self.assertTrue(normal == self.frame("still-manual"))
            self.expect("POWER cover closed", b"{")
            self.assertTrue(normal != self.frame("latched"))
            self.tap_right()
            self.expect("POWER simulated Charging paused", b"{{!")
            self.expect("POWER resumed", b"}")
            self.assertTrue(before == self.frame("restored"))
            self.uart.sendall(b"q")

    def test_battery_recovers_in_standby(self):
        with self.reader(ram_shelf=True):
            self.expect("ROOM Read page=1 ", b"r")
            before = self.frame("page")
            for recovered in (low.CHARGE | 2, low.DRAIN | 8):
                self.set_level(recovered)
                self.expect("POWER standby cover", b"{")
                reference = self.frame("healthy")
                self.expect("POWER resumed", b"}")
                self.set_level(low.DRAIN | 4)
                self.expect("POWER standby low-battery", b"n")
                self.set_level(recovered)
                self.expect("POWER cover closed", b"{")
                self.assertTrue(reference == self.frame("after-recovery"))
                # The redraw observed recovery. A later drop is eligible
                # for one new warning even if it happened before wake.
                self.set_level(low.DRAIN | 3)
                self.expect("POWER resumed", b"}")
                self.assertTrue(before == self.frame("same-page"))
                self.expect("POWER standby low-battery", b"n")
                self.set_level(recovered)
                self.expect("POWER resumed", b"n")
                self.assertTrue(before == self.frame("after-wake"))
            self.set_level(low.DRAIN | 2)
            self.expect("POWER standby low-battery", b"n")
            self.expect("POWER resumed", b"n")
            self.expect("ROOM Read page=2 ", b"n")
            self.uart.sendall(b"q")

    def test_critical_warning(self):
        with self.reader():
            self.set_level(low.DRAIN | 2)
            # Open duplicates have no effect on the pending discharge alert.
            self.expect("POWER standby low-battery", b"}}r")
            previous = self.frame("battery")
            self.expect("POWER cover closed", b"{")
            closed = self.frame("battery-closed")
            self.assertTrue(previous != closed)
            self.assertTrue(previous[:960*1272*3] == closed[:960*1272*3])
            self.tap_right()
            self.expect("POWER simulated Unknown", b"~")
            self.expect("POWER resumed", b"}")
            self.expect("ROOM Read page=1 ", b"r")
            self.uart.sendall(b"q")

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko(self):
        with self.reader(ko=True):
            self.expect("KO opening book=1", b"}}r")
            self.expect("KO reading book=1 page=1 ")
            time.sleep(1.2)
            self.exercise_closed()
            key = self.state.ids[0]
            self.assertGreaterEqual(self.state.get("log:" + key, {})["stats"][0], 1)
            self.assertEqual(self.state.get("ko:" + key, [])[0], 1)
            self.expect("KO reading book=1 page=2 ", b"n")
            self.assertEqual(self.state.get("ko:" + key, [])[0], 2)
            self.uart.sendall(b"q")


if __name__ == "__main__":
    unittest.main()
