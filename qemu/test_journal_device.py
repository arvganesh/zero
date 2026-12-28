"""Exercise only the synthetic amaro32 journal with disposable local fixtures."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import unittest

from qemu.entry_audit import Monitor

BASE = 0x110ff000
ID = bytes(range(32))
HEADER = b"ZERONVM1" + ID + bytes(472)
EMPTY = HEADER + bytes(32768)
BLOCK = bytes(range(256)) * 2
ARGS = [os.environ.get("AMARO_QEMU", "qemu/qemu-system-aarch64"),
        "-machine", "amaro32", "-accel", "tcg", "-S", "-nodefaults",
        "-display", "none", "-nic", "none"]
DRIVE = "if=pflash,index=0,format=raw,auto-read-only=off"


class JournalDevice(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "blocks"
        self.path.write_bytes(EMPTY)
        self.path.chmod(0o600)

    @contextmanager
    def machine(self, *, attached=True, fault=None):
        host, peer = socket.socketpair()
        with host, peer, host.makefile("rb") as lines, self.path.open("r+b") as image:
            host.settimeout(3)
            self.host, self.lines = host, lines
            fds = [peer.fileno()]
            args = [*ARGS, "-qmp", "stdio", "-qtest-log", os.devnull,
                    "-chardev", f"socket,id=wire,fd={peer.fileno()}",
                    "-qtest", "chardev:wire"]
            if attached:
                # QEMU otherwise first tries to open an O_RDONLY descriptor.
                args.extend(["-add-fd", f"fd={image.fileno()},set=1",
                             "-drive", f"file=/dev/fdset/1,{DRIVE}"])
                fds.append(image.fileno())
            if fault:
                args.extend(["-global", "amaro-journal." + fault])
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=fds, bufsize=0) as vm:
                peer.close()
                try:
                    self.monitor = Monitor(vm, seconds=10)
                    self.assertEqual(len(self.monitor.command("query-block")), int(attached))
                    self.assertFalse(self.monitor.command("query-status")["running"])
                    yield
                    self.monitor.command("quit")
                    self.assertEqual(vm.wait(timeout=3), 0)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=3)

    def read(self, offset):
        self.host.sendall(f"readl {BASE+offset:#x}\n".encode())
        line = self.lines.readline(80)
        self.assertRegex(line, rb"^OK 0x[0-9a-fA-F]+\n$")
        return int(line.split()[1], 16)

    def write(self, offset, value):
        self.host.sendall(f"writel {BASE+offset:#x} {value:#x}\n".encode())
        self.assertEqual(self.lines.readline(80), b"OK\n")

    def select(self, index):
        self.write(4, index)
        self.assertEqual(self.read(4), index)
        self.assertEqual(self.read(12), 0 if index < 64 else 2)

    def fill(self, payload=BLOCK):
        for i, (word,) in enumerate(struct.iter_unpack("<I", payload)):
            self.write(0x200 + 4 * i, word)

    def command(self, command, status):
        self.write(8, command)
        self.assertEqual(self.read(12), status)

    def counters(self):
        return tuple(self.monitor.command("qom-get", path="/machine/journal", property=key)
                     for key in ("reads", "writes", "flushes"))

    def test_absent(self):
        with self.machine(attached=False):
            self.write(4, 1)
            self.fill()
            self.write(8, 2)
            for offset in (0, 4, 12, 32, 512, 1020):
                self.assertEqual(self.read(offset), 0)
            self.assertEqual(self.counters(), (0, 0, 0))

    def test_last_block_and_cold_reopen(self):
        with self.machine():
            self.assertEqual(self.read(0), 0x314d564e)
            self.assertEqual([self.read(i) for i in range(32, 64, 4)],
                             list(struct.unpack("<8I", ID)))
            self.select(63)
            self.fill()
            self.command(2, 1)
            self.assertEqual(self.counters(), (0, 1, 1))
            self.assertEqual(self.path.read_bytes(), EMPTY[:-512] + BLOCK)
        with self.machine():
            self.select(63)
            self.command(1, 1)
            data = b"".join(struct.pack("<I", self.read(i)) for i in range(512, 1024, 4))
            self.assertEqual(data, BLOCK)
            self.assertEqual(self.counters(), (1, 0, 0))
            self.command(2, 2)  # A completed read cannot be reused as a write.

    def test_invalid_or_incomplete_requests(self):
        with self.machine():
            for index in (64, 0xffffffff):
                self.select(index)
                self.fill()
                self.command(2, 2)
                self.command(1, 2)
            self.select(1)
            self.fill(BLOCK[:-4])
            self.write(512, 0)  # 128 writes, only 127 distinct words.
            self.command(2, 2)
            self.write(1020, 1)
            self.command(2, 2)
            self.select(1)
            self.fill()
            self.select(0)
            self.command(2, 2)
            self.select(1)
            self.fill()
            self.command(3, 2)
            self.command(2, 2)
            self.select(1)
            self.fill()
            self.write(1024, 0)
            self.command(2, 2)
            self.assertEqual(self.counters(), (0, 0, 0))
        self.assertEqual(self.path.read_bytes(), EMPTY)

    def test_abort_and_prefix_fault(self):
        for fault, length in (("cut-write=2", 64), ("fail-write=2", 0)):
            with self.subTest(fault=fault):
                original = HEADER + b"X" * 32768
                self.path.write_bytes(original)
                with self.machine(fault=fault):
                    self.select(63)
                    self.fill()
                    self.command(2, 1)
                    self.select(0)
                    self.fill()
                    self.command(2, 2)
                    self.command(2, 2)
                    self.assertEqual(self.counters(), (0, 2, 2 if length else 1))
                self.assertEqual(self.path.read_bytes(),
                                 HEADER + BLOCK[:length] + original[512+length:-512] + BLOCK)

    def test_reset_drops_unsubmitted_payload(self):
        with self.machine():
            self.select(0)
            self.fill()
            self.command(2, 1)
            self.select(1)
            self.fill()
            self.monitor.command("system_reset")
            while not self.monitor.resets:
                self.monitor.command("query-status")
            self.assertEqual(self.counters(), (0, 0, 0))
            for offset in (4, 12, 512, 1020):
                self.assertEqual(self.read(offset), 0)
            self.command(2, 2)
        self.assertEqual(self.path.read_bytes(), HEADER + BLOCK + EMPTY[1024:])

    def test_invalid_files_and_drive_modes(self):
        # A block-layer size check alone can miss a one-byte truncation.
        files = (EMPTY[:-1], EMPTY[:-512], EMPTY + b"X", b"x" + EMPTY[1:],
                 EMPTY[:8] + bytes(len(EMPTY)-8), EMPTY[:511] + b"x" + EMPTY[512:])
        for index, data in enumerate(files):
            with self.subTest(case=index):
                self.rejected(data)
        for option in ("readonly=on", "snapshot=on", "cache=unsafe"):
            with self.subTest(option=option):
                self.rejected(EMPTY, "," + option)

    def rejected(self, data, extra=""):
        self.path.write_bytes(data)
        name = str(self.path).replace(",", ",,")
        result = subprocess.run([*ARGS, "-drive", f"file={name},{DRIVE}{extra}"],
                                capture_output=True, timeout=3)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"amaro-journal", result.stderr)
        self.assertEqual(self.path.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
