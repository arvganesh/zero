"""Check the AO5 front light with a virtual clock and generated Y4 swatches."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

from qemu.entry_audit import Monitor


QEMU = os.environ.get("AMARO_QEMU", "qemu/qemu-system-aarch64")
ARGS = [QEMU, "-machine", "amaro32", "-accel", "qtest", "-display", "none",
        "-nic", "none", "-nodefaults", "-qtest-log", os.devnull]
LOW, HIGH = 0x400100, 0x6400100
WIDTH, HEIGHT = 1272, 1696
TCON, MEMORY, IMAGE = 0x14000000, 0x40000000, 0x41000000
TAG = 0x5a4c0000
DELAY = 100000


def lamp(offset):
    return ["-global", f"amaro-hwtcon.frontlight-offset={offset:#x}"]


def color(level, warmth):
    # Compute the expected paper color as a blend of ambient, cool and
    # amber whites. The denominator is 24 * 24, rounded half up.
    return tuple((160 * (24 - level) * 24 + level * (255 * (24 - warmth) + warm * warmth)
                  + 288) // 576 for warm in (255, 224, 183))


class FrontLight(unittest.TestCase):
    @contextmanager
    def board(self, offset=None):
        host, peer = socket.socketpair()
        args = [*ARGS, "-chardev", f"socket,id=wire,fd={peer.fileno()}",
                "-qtest", "chardev:wire", "-qmp", "stdio"]
        if offset is not None:
            args.extend(lamp(offset))
        with (host, peer, host.makefile("rb") as lines, tempfile.TemporaryDirectory() as folder,
              subprocess.Popen(args, pass_fds=(peer.fileno(),), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, bufsize=0) as vm):
            peer.close()
            host.settimeout(3)
            self.host, self.lines = host, lines
            self.ppm = Path(folder) / "paper.ppm"
            try:
                self.qmp = Monitor(vm, seconds=20).command
                self.assertEqual(self.qmp("query-block"), [])
                yield
                self.qmp("quit")
                self.assertEqual(vm.wait(timeout=3), 0)
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=3)

    def command(self, text):
        self.host.sendall((text + "\n").encode("ascii"))
        line = self.lines.readline(120)
        self.assertTrue(line == b"OK\n" or line.startswith(b"OK "), (text, line))
        return line[2:].strip()

    def put(self, offset, value):
        self.command(f"writel {MEMORY + offset:#x} {value:#x}")

    def write(self, addr, value):
        self.command(f"writel {TCON + addr:#x} {value:#x}")

    def read(self, addr):
        return int(self.command(f"readl {TCON + addr:#x}"), 16)

    def start(self, y=0, *, mismatch=False):
        # The 16 top-left pixels retain every gray level. Later refreshes
        # touch a different row, requiring the light to affect retained ink.
        samples = bytes((i << 4) | (15 - i) for i in range(16))
        pos = IMAGE + WIDTH * y
        self.command(f"write {pos:#x} 16 0x{samples.hex()}")
        write = self.write
        write(0xd00c, HEIGHT << 16 | WIDTH)
        write(0x8010, 1)
        write(0x9010, 1)
        write(0xa008, 1)
        write(0xa014, 0x50)
        write(0xdf08, IMAGE)
        write(0xd020, y << 16)
        write(0xd024, 1 << 16 | 16)
        write(0x4d00, 2 * HEIGHT + 1)
        for n in range(2):
            if mismatch and n:
                self.command(f"writeb {pos:#x} 0xff")
            work = 0x44d00000 + n * 2 * WIDTH * HEIGHT
            write(0xdf00, work)
            write(0xdf04, work)
            write(0xd028, (2 + n) << 4 | 1)
            write(0xd028, (2 + n) << 4)
            self.assertEqual(self.read(0xa004), 1)
            write(0xa004, 0)
        write(0x400c, 1)
        for n in range(2):
            write(0x4dc0, y + n * HEIGHT)
            write(0x4dc4, 16 << 16 | 1)
            write(0x4dc8, (2 + n) * 17)
        write(0x4d04, 12)
        write(0x4204, 1)
        write(0x7004, 0x0c000000)
        write(0x7000, 0x800003ff)
        write(0x6000, 7)

    def complete(self, remaining=DELAY):
        self.command(f"clock_step {remaining}")
        self.assertEqual(self.read(0x4008), 2)
        self.assertEqual(self.read(0x4d58), 12)
        self.assertEqual(self.read(0x4d04), 0)
        self.write(0x4008, 0)
        self.write(0x4d50, 12)

    def screen(self):
        self.qmp("screendump", filename=str(self.ppm), format="ppm")
        image = self.ppm.read_bytes().split(b"\n", 3)
        self.assertEqual(image[:3], [b"P6", b"1272 1696", b"255"])
        self.assertEqual(len(image[3]), WIDTH * HEIGHT * 3)
        return image[3]

    def swatches(self, white):
        data = self.screen()
        expected = bytes((i * c + 7) // 15 for i in range(16) for c in white)
        self.assertEqual(data[:48], expected)
        self.assertEqual(data[-3:], bytes(white))

    def test_disabled_keeps_exact_monochrome(self):
        with self.board():
            self.put(LOW, TAG | 0x180c)
            self.put(HIGH, TAG)
            self.start()
            self.complete()
            self.swatches((255, 255, 255))

    def test_reader_locations_and_color(self):
        for selected, other in ((LOW, HIGH), (HIGH, LOW)):
            with self.subTest(offset=selected), self.board(selected):
                self.put(other, TAG | 0x1234)
                for row, (level, warmth) in enumerate(((24, 0), (24, 24), (6, 12), (12, 6),
                                                        (0, 24), (0, 0), (1, 1), (23, 23))):
                    self.put(selected, TAG | warmth << 8 | level)
                    self.start(row)
                    self.complete()
                    self.swatches(color(level, warmth))

    def test_bad_words_and_reset(self):
        with self.board(LOW):
            for row, value in enumerate((0, 0xffffffff, TAG | 25, TAG | 25 << 8 | 1,
                                         0x5a4d1818, 0x5a4c8018, 0x5a4c1880)):
                self.put(LOW, value)
                self.start(row)
                self.complete()
                self.swatches((160, 160, 160))
            self.put(LOW, TAG | 0x1818)
            self.start()
            self.complete()
            self.swatches((255, 224, 183))
            self.qmp("system_reset")
            self.qmp("query-status")
            self.assertTrue(self.screen() == bytes([160]) * (WIDTH * HEIGHT * 3))

    def test_latch_only_on_successful_completion(self):
        with self.board(LOW):
            self.put(LOW, TAG | 24)
            self.start()
            self.command(f"clock_step {DELAY - 1}")
            self.assertEqual(self.read(0x4d58), 0)
            self.put(LOW, TAG | 0x1818)
            self.complete(1)
            self.put(LOW, TAG)
            self.swatches((255, 224, 183))
            self.start(mismatch=True)
            self.command(f"clock_step {DELAY}")
            self.assertEqual(self.read(0x4d58), 0)
            self.swatches((255, 224, 183))

    def test_unknown_offset_rejected(self):
        for offset in (4, LOW - 4, LOW + 1, HIGH + 4, 0xfffffffc):
            result = subprocess.run([*ARGS, *lamp(offset), "-qtest", "stdio"],
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Invalid AO5 frontlight-offset", result.stderr)


if __name__ == "__main__":
    unittest.main()
