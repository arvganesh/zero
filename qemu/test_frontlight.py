"""Drive the real Zero UI with virtual touches and check the display and profile."""
from contextlib import contextmanager, redirect_stderr
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_ram_map import IOMEM
import amaro
from qemu import (battery, frontlight, light_profile, light_trial, ram_shelf, test_light_model,
                  test_power, usb_live)


class Monitor(unittest.TestCase):
    def test_unavailable_or_untrusted_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            bad = folder / light_profile.NAME
            bad.write_bytes(b"old")
            with redirect_stderr(io.StringIO()) as messages:
                self.assertEqual(frontlight.preferences(folder), (None, light_profile.DEFAULT))
            self.assertIn("temporary", messages.getvalue())
            with frontlight.watch(folder/"missing", None, light_profile.DEFAULT):
                pass
            self.assertEqual(bad.read_bytes(), b"old")
        for bad in (0, True, light_profile.DEFAULT | 31):
            with self.assertRaises(ValueError):
                frontlight.attach([], bad)

    def test_invalid_final_word_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "sample"
            with path.open("wb") as stream:
                stream.seek(frontlight.OFFSET + 4)
                stream.write(struct.pack("<I", light_profile.DEFAULT | 31))
            with frontlight.watch(path, folder, light_profile.DEFAULT):
                pass
            self.assertFalse((folder / light_profile.NAME).exists())


class Controls(unittest.TestCase):
    boot = test_power.PowerTests.boot
    qmp = test_power.PowerTests.qmp
    frame = test_power.PowerTests.frame
    expect = test_power.PowerTests.expect

    @contextmanager
    def reader(self, *, ko=False, ram_shelf=False, word=light_profile.DEFAULT):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            self.folder = Path(tmp)
            dtb = self.folder / "fixture.dtb"
            dtb.write_bytes(compile_tree(DTS))
            self.args = amaro.reading_room(self.folder, dtb, amaro.DEMO_SHELF,
                                           ko=ko, ram_shelf=ram_shelf)
            self.args += ["-display", "none", "-qmp", "stdio"]
            frontlight.attach(self.args, word)
            with (patch.object(sys, "platform", "darwin"),
                  patch.object(battery, "sample", return_value=0),
                  battery.monitor(self.args, self.folder, interval=600) as ram,
                  frontlight.watch(ram, self.folder, word, interval=600),
                  self.boot(ram_shelf=ram_shelf)):
                self.ram = ram
                yield
                self.uart.sendall(b"q")
            self.saved = light_profile.load(self.folder)

    def light(self, brightness, warmth, dark=False):
        self.expect(f"LIGHT brightness={brightness} warmth={warmth} dark={str(dark).lower()}")

    def tap(self, x, y):
        usb_live.tap(self.qmp, x, y)

    def test_cold_reader(self):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            folder = Path(tmp)
            _, metrics = amaro.room.fonts(amaro.OUT)
            plain = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], metrics, folder))
            before = set(folder.iterdir())
            result = light_trial.run(folder, compile_tree(DTS), IOMEM, plain)
            self.assertEqual(set(folder.iterdir()), before)
            self.assertEqual(result["simulation"], "passed")
            self.assertEqual((result["cold_boots"], result["rgb_frames"]), (2, 27))
            self.assertEqual(result["mmc_events"], 0)
            self.assertFalse(result["hardware_ready"])
            for key in ("standby_off", "wake_restored", "independent_modes", "profile_reopened"):
                self.assertTrue(result[key])

    def test_touch_and_sleep(self):
        with self.reader():
            self.tap(539, 68)
            self.light(24, 0)
            self.tap(636, 550)
            self.light(12, 0)
            self.tap(1131, 550)
            self.light(13, 0)
            self.tap(764, 865)
            self.light(13, 16)
            self.tap(141, 865)
            self.light(13, 15)
            before = self.frame("adjusted")
            self.assertEqual(tuple(before[:3]), test_light_model.color(13, 15))
            self.uart.sendall(b"{]}")
            self.expect("POWER standby cover")
            self.expect("POWER simulated Charging")
            self.expect("POWER resumed")
            self.assertTrue(before == self.frame("wake"))
            self.tap(636, 1530)
            self.expect("ROOM Home page=1")
            self.uart.sendall(b"r")
            self.expect("ROOM Read page=1")
            self.tap(678, 74)
            self.light(13, 15)
            self.tap(262, 1205)
            self.light(0, 15)
            self.tap(110, 62)
            self.expect("ROOM Read page=1")
            self.uart.sendall(b"td")
            self.expect("ROOM Type")
            self.expect("ROOM Type")
            self.tap(380, 1198)
            self.light(8, 12, True)
            self.uart.sendall(b"+.")
            self.light(9, 12, True)
            self.light(9, 13, True)
            self.uart.sendall(b"LdL")
            self.expect("ROOM Type")
            self.expect("ROOM Type")
            self.light(0, 15)
        self.assertEqual(self.saved, 0x5a400000 | 15 << 5 | 9 << 10 | 13 << 15)

    def test_low_battery_consumes_adjustment_and_wake(self):
        with self.reader():
            self.uart.sendall(b"L2")
            self.light(24, 0)
            self.light(8, 12)
            before = self.frame("bedtime")
            with self.ram.open("r+b", buffering=0) as stream:
                stream.seek(battery.OFFSET)
                stream.write(struct.pack("<I", battery.MAGIC | battery.DISCHARGING | 4))
            self.tap(1131, 550)
            self.expect("POWER standby low-battery")
            self.assertEqual(tuple(self.frame("low")[:3]), test_light_model.color(0, 0))
            self.tap(1131, 550)
            self.expect("POWER resumed")
            self.assertTrue(self.frame("return") == before)
            self.tap(1131, 550)
            self.light(9, 12)
        self.assertEqual(self.saved, light_profile.DEFAULT & ~1023 | 9 | 12 << 5)

    def test_diskless_and_bounds(self):
        with self.reader(ram_shelf=True, word=0x5a400000 | 1 | 23 << 5):
            self.uart.sendall(b"L")
            self.light(1, 23)
            self.uart.sendall(b"--..")
            self.light(0, 23)
            self.light(0, 23)
            self.light(0, 24)
            self.light(0, 24)
            self.tap(1010, 1205)
            self.light(8, 12)
            self.tap(636, 1205)
            self.light(24, 0)
            self.uart.sendall(b"L")
            self.expect("ROOM Home")
        self.assertEqual(self.saved, 0x5a400018)

    @unittest.skipUnless(os.getenv("INKLAB_TEST_KO"), "enable with INKLAB_TEST_KO=1")
    def test_ko_sheet(self):
        with self.reader(ko=True):
            self.uart.sendall(b"r")
            self.expect("KO opening book=1")
            self.expect("KO reading book=1 page=1 ")
            self.uart.sendall(b"t")
            self.sheet(1)
            self.tap(165, 914)
            self.light(24, 0)
            self.tap(1010, 1205)
            self.light(8, 12)
            self.tap(636, 1530)
            self.sheet(1)
            self.uart.sendall(b"t")
            self.sheet(0)
            self.uart.sendall(b"n")
            self.expect("KO reading book=1 page=2 ")
            self.uart.sendall(b"L")
            self.light(8, 12)
        self.assertEqual(self.saved, light_profile.DEFAULT & ~1023 | 8 | 12 << 5)

    def sheet(self, number):
        for _ in range(16):
            line = self.console.readline()
            self.assertTrue(line.startswith(b"KO frame="), line)
            if f" controls={number} ".encode() in line:
                return
        self.fail("Missing KOReader panel")
