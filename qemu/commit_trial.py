"""Verify guest save confirmations and interrupted saves on the diskless AO5 simulator."""
import argparse
from contextlib import contextmanager, redirect_stderr
import errno
import hashlib
import io
import json
from pathlib import Path
import select
import socket
import struct
import subprocess
import tempfile
import time
from unittest.mock import patch

from . import cross_display, entry_audit, journal, readiness

HOLD = 0.20


class Console:
    """Keep read-ahead visible when testing the absence of a premature response."""

    def __init__(self, uart):
        self.uart = uart
        self.pending = b""
        self.sequence = 0

    def line(self, key=b""):
        if key:
            self.uart.sendall(key)
        deadline = time.monotonic() + 10
        while b"\n" not in self.pending:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.uart], [], [], left)[0]:
                raise TimeoutError("No guest response in save rehearsal")
            data = self.uart.recv(2048)
            if not data or len(self.pending) + len(data) > 4096:
                raise RuntimeError("Truncated or oversized journal console response")
            self.pending += data
        line, self.pending = self.pending.split(b"\n", 1)
        return line + b"\n"

    def expect(self, prefix, key=b""):
        if not self.line(key).startswith(prefix):
            raise RuntimeError(f"Expected {prefix.decode().strip()} during save rehearsal")

    def screen(self, page, marks=0, *, key=b"", name="Read"):
        self.expect(f"ROOM {name} page={page} size=1 dark=false marks={marks} ".encode(), key)

    def checkpoint(self, key, generation, page, marks=0, *, opened=True, dark=False):
        line = self.line(key)
        frame = journal.CONFIRMED_FRAME.fullmatch(line)
        self.sequence += 1
        if not frame or int(frame[1]) != self.sequence or frame[2] != b"0":
            raise RuntimeError("Missing or out-of-order save request")
        block = bytes.fromhex(frame[3].decode("ascii"))
        if (struct.unpack_from("<Q", block, 8)[0] != generation or
                struct.unpack_from("<HBBBB", block, 48) != (page, 1, int(opened), int(dark), marks)):
            raise RuntimeError("Unexpected saved reading position")
        return line, block

    def quiet(self, seconds):
        if self.pending or select.select([self.uart], [], [], seconds)[0]:
            raise RuntimeError("Guest advanced before the pending save was confirmed")


class Reader:
    def __init__(self, console, state, slots, monitor, ppm):
        self.console = console
        self.state = state
        self.slots = slots
        self.monitor = monitor
        self.ppm = ppm

    def frame(self):
        self.monitor.command("screendump", filename=str(self.ppm.absolute()), format="ppm")
        return cross_display.luminance(self.ppm.read_bytes())

    def copies(self):
        return [(p.read_bytes(), p.stat().st_mtime_ns) for p in self.slots]

    def save(self, key, generation, page, marks=0, *, cover=False):
        before = self.copies()
        line, block = self.console.checkpoint(key, generation, page, marks)
        if cover:
            # The presenter has already completed this page. ROOM and handling
            # of the queued cover edge must wait for the host's response.
            shown = self.frame()
            self.console.uart.sendall(b"{")
            self.console.quiet(HOLD)
            if before != self.copies() or shown != self.frame():
                raise RuntimeError("Slots or displayed page changed while save was pending")
            self.console.quiet(0)
        if not self.state.consume(line):
            raise RuntimeError("Host ignored save request")
        after = self.copies()
        target = (generation - 1) % 2
        if after[target][0] != block or after[1-target] != before[1-target]:
            raise RuntimeError("Unexpected slot change during confirmed save")
        self.console.screen(page, marks)
        if cover:
            self.console.expect(b"POWER standby cover\n")
            if self.frame() == shown:
                raise RuntimeError("Cover close did not present standby")
            self.console.expect(b"POWER resumed\n", b"}")
            if self.frame() != shown or self.copies() != after:
                raise RuntimeError("Wake changed the saved page or journal")

    def fail(self, reason):
        before = self.copies()
        line, _ = self.console.checkpoint(b"n", 3, 3)
        shown = self.frame()
        if reason == "storage":
            error = OSError(errno.EIO, "Injected save failure")
            with (patch.object(journal.os, "pwrite", side_effect=error) as write,
                  redirect_stderr(io.StringIO())):
                if not self.state.consume(line) or write.call_count != 1 or not self.state.failed:
                    raise RuntimeError("Storage failure was not exercised")
        elif reason != "timeout":
            raise ValueError("Unknown failure rehearsal")
        # For timeout, deliberately deliver neither the checkpoint nor an ACK.
        self.console.expect(f"JOURNAL unconfirmed book=1 reason={reason}\n".encode())
        self.console.screen(3)
        warning = self.frame()
        split = 137 * 1272  # Reading caption ends above the horizontal rule.
        if shown[:split] == warning[:split] or shown[split:] != warning[split:]:
            raise RuntimeError("Expected a warning in the header over the unchanged page")
        # No intervening checkpoint, even after another forward and back turn.
        self.console.screen(4, key=b"n")
        if self.frame()[split:] == warning[split:]:
            raise RuntimeError("Reading stalled after the save failed")
        self.console.screen(3, key=b"p")
        if self.frame() != warning or self.copies() != before:
            raise RuntimeError("Save failure changed prior journal data or cleared the warning")


@contextmanager
def _boot(root, attempt, generation, page, marks=0):
    import amaro
    folder = root / str(attempt)
    folder.mkdir()
    trace = folder / "mmio.log"
    with journal.profile(root / "pairs", confirmed=True) as state:
        args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                  ram_shelf=True, state=state)
        digest = hashlib.sha256((folder / "reader.elf").read_bytes()).hexdigest()
        key = journal.key_for(state.ids[0])
        slots = [root / "pairs" / journal.block_name(key, i) for i in range(2)]
        uart, guest = socket.socketpair()
        with uart, guest, state.confirmations(args, folder):
            if ("-kernel" not in args or (folder / "room.raw").exists() or
                    any(opt in args for opt in ("-drive", "-blockdev", "-bios", "-sd"))):
                raise RuntimeError("Expected diskless ARM32 launch")
            uart.settimeout(10)
            console = Console(uart)
            fd = guest.fileno()
            args += ["-display", "none", "-nic", "none", "-qmp", "stdio",
                     "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart",
                     "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
            with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, bufsize=0) as vm:
                guest.close()
                try:
                    monitor = entry_audit.Monitor(vm, seconds=25)
                    reader = Reader(console, state, slots, monitor, folder / "panel.ppm")
                    for prefix in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", b"PASS RAM shelf records="):
                        console.expect(prefix)
                    if generation:
                        console.expect(f"JOURNAL recovered book=1 generation={generation}\n".encode())
                    console.screen(page, marks, name="Home")
                    if generation:
                        console.screen(page, marks, key=b"r")
                    yield reader, digest
                    console.expect(b"DONE micro\n", b"q")
                    if vm.wait(timeout=5) != 0:
                        raise RuntimeError("Confirmation guest did not exit cleanly")
                finally:
                    if vm.poll() is None:
                        vm.kill()
    if readiness.trace_counts(trace)["mmc"]:
        raise RuntimeError("Unexpected MMC activity in save rehearsal")


def run():
    """Exercise success, queued cover, storage error, missing ACK and restart."""
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        with _boot(root, 1, 0, 1) as (reader, digest):
            reader.save(b"r", 1, 1)
            reader.save(b"n", 2, 2, cover=True)
            reader.fail("storage")
        with _boot(root, 2, 2, 2) as (reader, second):
            reader.fail("timeout")
        with _boot(root, 3, 2, 2) as (reader, third):
            reader.save(b"n", 3, 3)
            reader.save(b"b", 4, 3, 1)
        with _boot(root, 4, 4, 3, 1) as (_, final):
            if not digest == second == third == final:
                raise RuntimeError("Reader changed between confirmation rehearsal boots")
        return dict(simulation="passed", hardware_ready=False, reader_sha256=digest, mmc_events=0,
                    cold_boots=4, queued_cover=True, wake_restored=True, failures=["storage", "timeout"],
                    continued_reading=True, warning_redrawn=True, recovered_generation=2,
                    recovered_page=2, final_generation=4, final_page=3, final_bookmarks=1)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=2))
