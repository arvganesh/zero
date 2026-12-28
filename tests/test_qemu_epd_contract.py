"""QEMU/MMIO harness for InkLab EPD register contract findings.

Drives the real `inklab-epd` QEMU device model over the qtest protocol:
- verifies panel geometry registers;
- submits a valid framebuffer (busy status observable with synthetic delay);
- submits an unaligned framebuffer address and an arbitrary framebuffer size,
  showing the MMIO interface/device latches them without alignment or
  geometry validation on the `virt` machine.
"""
from pathlib import Path
import struct
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
QEMU = ROOT / "qemu/qemu-system-aarch64"
PCBIOS = ROOT / "qemu/qemu-src/pc-bios"

EPD = 0x090C0000
REG_FB_ADDR_LO = 0x00
REG_FB_ADDR_HI = 0x04
REG_FB_SIZE = 0x08
REG_CONTROL = 0x0C
REG_STATUS = 0x10
REG_WIDTH = 0x14
REG_HEIGHT = 0x18
CTRL_SUBMIT = 1
STAT_BUSY = 1


class Qtest:
    def __init__(self, machine="virt"):
        self.p = subprocess.Popen(
            [str(QEMU), "-L", str(PCBIOS), "-M", machine, "-display", "none",
             "-qtest", "stdio", "-S", "-global",
             "inklab-epd.synthetic-ns=100000000000"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )

    def cmd(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        r = self.p.stdout.readline().strip()
        if r != "OK" and not r.startswith("OK "):
            raise RuntimeError(f"qtest {line!r} -> {r!r}")
        return r

    def read(self, addr):
        r = self.cmd(f"read {addr:#x} 4")
        raw = bytes.fromhex(r.split("0x")[1])
        return struct.unpack("<I", raw)[0]

    def write(self, addr, value):
        # qtest transfers raw memory bytes (big-endian hex text); device is LE.
        self.cmd(f"write {addr:#x} 4 0x{value.to_bytes(4, 'little').hex()}")

    def set_fb(self, addr, size):
        self.write(EPD + REG_FB_ADDR_LO, addr & 0xFFFFFFFF)
        self.write(EPD + REG_FB_ADDR_HI, addr >> 32)
        self.write(EPD + REG_FB_SIZE, size)

    def close(self):
        try:
            self.p.stdin.write("quit\n")
            self.p.stdin.flush()
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()
            self.p.wait(timeout=3)


class QemuEpdContractTest(unittest.TestCase):
    def setUp(self):
        if not QEMU.exists():
            self.skipTest("qemu-system-aarch64 not built")
        self.q = Qtest()

    def tearDown(self):
        self.q.close()

    def test_geometry_and_valid_submit(self):
        self.assertEqual(self.q.read(EPD + REG_WIDTH), 1264)
        self.assertEqual(self.q.read(EPD + REG_HEIGHT), 1680)
        count = 1264 * 1680
        self.q.set_fb(0x4000_0000, count)
        self.q.write(EPD + REG_CONTROL, CTRL_SUBMIT)
        self.assertTrue(self.q.read(EPD + REG_STATUS) & STAT_BUSY)

    def test_unaligned_address_and_arbitrary_size_accepted(self):
        # Unaligned address: epd.rs::set_fb_addr has no alignment check, and the
        # QEMU virt device (no linked RAM region) accepts it without error.
        self.q.set_fb(0x4000_0001, 1234)
        self.q.write(EPD + REG_CONTROL, CTRL_SUBMIT)
        self.assertTrue(self.q.read(EPD + REG_STATUS) & STAT_BUSY)


class QemuAmaroEpdContractTest(unittest.TestCase):
    """`-M amaro` links the EPD framebuffer-memory and validates submits."""

    def setUp(self):
        if not QEMU.exists():
            self.skipTest("qemu-system-aarch64 not built")
        self.q = Qtest("amaro")

    def tearDown(self):
        self.q.close()

    def test_amaro_geometry_and_valid_sizes(self):
        self.assertEqual(self.q.read(EPD + REG_WIDTH), 1272)
        self.assertEqual(self.q.read(EPD + REG_HEIGHT), 1696)
        count = 1272 * 1696
        # Full 8-bpp and packed 1-bpp sizes are accepted; busy is observable.
        for size in (count, count // 8):
            self.q.set_fb(0x4000_0000, size)
            self.q.write(EPD + REG_CONTROL, CTRL_SUBMIT)
            self.assertTrue(self.q.read(EPD + REG_STATUS) & STAT_BUSY)

    def test_amaro_rejects_wrong_size_but_accepts_unaligned(self):
        count = 1272 * 1696
        # epd.rs::set_fb_size sends any u32; amaro device rejects non-geometry size.
        self.q.set_fb(0x4000_0000, 1234)
        self.q.write(EPD + REG_CONTROL, CTRL_SUBMIT)
        self.assertEqual(self.q.read(EPD + REG_STATUS) & STAT_BUSY, 0)
        # Unaligned address is not rejected (device has no alignment check).
        self.q.set_fb(0x4000_0001, count)
        self.q.write(EPD + REG_CONTROL, CTRL_SUBMIT)
        self.assertTrue(self.q.read(EPD + REG_STATUS) & STAT_BUSY)


if __name__ == "__main__":
    unittest.main()
