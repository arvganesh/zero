"""Lose display notifications and corrupt completion evidence in amaro32 QEMU."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

from . import cross_display, entry_audit, persistence, readiness

# Only this file's private amaro32 QTest socket can access the simulated registers.
FRAME_ENABLE, FRAME_STATUS = 0x14004004, 0x14004008
ACTIVE, ACTIVE_HI = 0x14004D04, 0x14004D08
CLEAR, RELEASED, START = 0x14004D50, 0x14004D58, 0x14006000
GIC_ENABLE, GIC_DISABLE = 0x0C000118, 0x0C000198
SCAN_IRQ = (1 << (215 % 32)) | (1 << (216 % 32))
GOOD = ("control", "lost_frame_irq", "lost_both_irqs")
BAD = ("missing_frame", "partial_release", "stale_before_submit")


def scan_count(trace):
    if readiness.trace_counts(trace)["mmc"]:
        raise RuntimeError("Display test unexpectedly accessed a card controller")
    return len(re.findall(rb"memory_region_ops_write .*?addr 0x0*14006000 value 0x0*7\b",
                          trace.read_bytes()))


class VirtualPanel:
    def __init__(self, wire):
        self.wire = wire

    def reg(self, addr, value=None):
        command = f"readl {addr:#x}" if value is None else f"writel {addr:#x} {value:#x}"
        self.wire.write((command+"\n").encode())
        response = self.wire.readline(128).split()
        if response[:1] != [b"OK"] or len(response) != (2 if value is None else 1):
            raise RuntimeError("Virtual register operation failed")
        if value is None:
            return int(response[1], 16)

    def wait(self, addr, value, mask=0xffffffff):
        deadline = time.monotonic() + 2
        while self.reg(addr) & mask != value:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Missed virtual panel transition at {addr:#x}")
            time.sleep(.003)

    def turn(self, uart, case):
        if case == "stale_before_submit":
            self.reg(ACTIVE_HI, 1)
            uart.sendall(b"n")
            return
        if case == "control":
            uart.sendall(b"n")
            return
        self.start_scan(uart, b"n")
        self.interrupt_fault(case)

    def start_scan(self, uart, command):
        # Clear the previous trigger before the new page. The board delays
        # completion so the real driver has time to sleep inside SVC 9.
        self.reg(START, 0)
        uart.sendall(command)
        self.wait(START, 7)

    def interrupt_fault(self, case):
        self.wait(GIC_ENABLE, SCAN_IRQ, SCAN_IRQ)
        if case == "lost_frame_irq":
            self.reg(FRAME_ENABLE, 0)
            if self.reg(FRAME_ENABLE) != 0:
                raise RuntimeError("Frame IRQ still enabled")
        else:
            self.reg(GIC_DISABLE, SCAN_IRQ)
            if self.reg(GIC_ENABLE) & SCAN_IRQ:
                raise RuntimeError("Scan IRQs still enabled")
        if self.reg(ACTIVE) != 12 or self.reg(FRAME_STATUS) or self.reg(RELEASED):
            raise RuntimeError("Fault injection missed the in-flight frame")
        if case in ("partial_release", "missing_frame"):
            self.wait(FRAME_STATUS, 2)
            if self.reg(RELEASED) != 12:
                raise RuntimeError("Expected both LUT releases before fault")
            if case == "partial_release":
                self.reg(CLEAR, 4)
                self.reg(CLEAR, 0)
                if self.reg(RELEASED) != 8:
                    raise RuntimeError("Partial release fault not applied")
            else:
                self.reg(FRAME_STATUS, 0)
                if self.reg(FRAME_STATUS):
                    raise RuntimeError("Lost frame status fault not applied")


def exercise(args, folder, state, case):
    if case not in GOOD + BAD or any(opt in args for opt in ("-bios", "-drive", "-sd", "-blockdev")):
        raise ValueError("Expected a known amaro32 diskless test case")
    trace, ppm = folder / "panel.log", folder / "panel.ppm"
    uart, guest = socket.socketpair()
    host, peer = socket.socketpair()
    uart.settimeout(8)
    host.settimeout(3)
    frames = []
    with uart, guest, host, peer, uart.makefile("rb") as console, host.makefile("rwb", buffering=0) as wire:
        cmd = [*args, "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-global", "amaro-hwtcon.refresh-ns=350000000",
               "-chardev", f"socket,id=uart,fd={guest.fileno()}", "-serial", "chardev:uart",
               "-chardev", f"socket,id=wire,fd={peer.fileno()}", "-qtest", "chardev:wire",
               "-qtest-log", "/dev/null", "-trace", "enable=memory_region_ops_*,file="+str(trace).replace(",", ",,")]
        with subprocess.Popen(cmd, pass_fds=(guest.fileno(), peer.fileno()), bufsize=0,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            guest.close()
            peer.close()

            def expect(prefix):
                line = console.readline(2048)
                if not line.startswith(prefix):
                    raise RuntimeError(f"{case} expected {prefix!r}, received {line[:80]!r}")
                return line

            def shown(screen, page):
                if not state.consume(expect(f"INKSAVE1 0 {page} ".encode())):
                    raise RuntimeError("Missing progress")
                expect(f"ROOM {screen} page={page} ".encode())
                if state.get(state.ids[0], None)[0] != page:
                    raise RuntimeError("Saved position differs from confirmed frame")
                qmp("screendump", filename=str(ppm.absolute()), format="ppm")
                frame = cross_display.luminance(ppm.read_bytes())
                if len(set(frame)) < 3:
                    raise RuntimeError("Empty panel")
                frames.append(hashlib.sha256(frame).hexdigest())

            try:
                qmp = entry_audit.Monitor(vm, seconds=25).command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected block device")
                for marker in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", b"PASS RAM shelf records="):
                    expect(marker)
                shown("Home", 1)
                uart.sendall(b"r")
                shown("Read", 1)
                VirtualPanel(wire).turn(uart, case)
                if case in GOOD:
                    shown("Read", 2)
                    uart.sendall(b"n")
                    shown("Read", 3)
                    uart.sendall(b"q")
                    expect(b"DONE micro\n")
                else:
                    expect(b"ERROR display unconfirmed\n")
                if vm.wait(timeout=5) or console.read(1):
                    raise RuntimeError("Unexpected output or exit after display trial")
            finally:
                if vm.poll() is None:
                    vm.kill()
    scans = scan_count(trace)
    expected = 4 if case in GOOD else 2 if case == "stale_before_submit" else 3
    if scans != expected or len(set(frames)) != len(frames):
        raise RuntimeError(f"{case} scan count {scans}, expected {expected}, or stale frame")
    return frames, scans


def run():
    import amaro
    amaro.OUT.mkdir(exist_ok=True, parents=True)
    cases = {}
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as temp:
        root = Path(temp)
        with persistence.profile(root / "profile") as state:
            args = amaro.reading_room(root, amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                      state=state, ram_shelf=True)
            reader = hashlib.sha256((root / "reader.elf").read_bytes()).hexdigest()
            for case in GOOD + BAD:
                frames, scans = exercise(args, root, state, case)
                if case == "control":
                    reference = frames
                elif frames != reference[:len(frames)]:
                    raise RuntimeError(f"Panel mismatch after {case}")
                page = state.get(state.ids[0], None)[0]
                if page != (3 if case in GOOD else 1):
                    raise RuntimeError("Unconfirmed page was saved")
                cases[case] = dict(scans=scans, confirmed=len(frames), saved_page=page)
    return dict(simulation="passed", hardware_ready=False, reader_sha256=reader, mmc_events=0, cases=cases)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=2))
