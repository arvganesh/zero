"""Exercise stale writeback completion on a generated, diskless Bellatrix reader."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import re
import socket
import subprocess
import tempfile

from . import (commit_trial, compare_bellatrix, cross_display, entry_audit, high_trial,
               panel_trial, ram_map, ram_shelf, readiness)
from .test_irq_trial import compile_tree
from .test_native_faults import DTS, records
from .test_ram_map import IOMEM

STATUS, TRIGGER, OUTPUT = 0x1500A01C, 0x15001020, 0x47400000
CASES = {"open": 1, "close": 2, "wake": 3, "control": 4}
ACCESS = re.compile(rb"memory_region_ops_(read|write) cpu (-?\d+) mr 0x[0-9a-f]+ "
                    rb"addr 0x([0-9a-f]+) value 0x([0-9a-f]+) size (\d+) name '[^']+'")


def check_trace(data, case):
    """Verify both checks, one trigger, completion and clear for every confirmed scan."""
    if case not in CASES:
        raise ValueError("Unknown display case")
    check_order(data, CASES[case], replay=case != "control")


def check_order(data, count, *, replay):
    if type(count) is not int or not 1 <= count <= 64 or type(replay) is not bool:
        raise ValueError("Unexpected scan count or replay mode")
    status = []
    writes = []
    first = True
    pending = []
    for line in data.splitlines():
        m = ACCESS.fullmatch(line)
        if not m:
            raise ValueError("Malformed Bellatrix trace")
        addr, value = int(m[3], 16), int(m[4], 16)
        if not (0x14000000 <= addr < 0x14010000 or 0x15000000 <= addr < 0x15010000):
            continue
        if value > 0xffffffff or m[5] != b"4":
            raise ValueError("Expected a 32-bit display access")
        if m[2] == b"-1":  # The QTest peer can only replay the previous virtual transfer.
            if m[1] == b"read" and addr != STATUS:
                raise ValueError("Unexpected peer register")
            if m[1] == b"write":
                if pending:
                    raise ValueError("Replay before scan acknowledgement")
                status.append(("replay", addr, value))
            continue
        if m[2] != b"0":
            raise ValueError("Unexpected display access")
        if pending and m[1] == b"write":
            # The preceding scan still has two latches to acknowledge.
            # IRQ order is independent, release must be deasserted last.
            if (addr, value) not in pending or (addr == 0x14004D50 and value == 0
                                                and (addr, 12) in pending):
                raise ValueError("Unexpected scan acknowledgement")
            pending.remove((addr, value))
            continue
        if addr == STATUS:
            if pending:
                raise ValueError("Next frame started before scan acknowledgement")
            status.append((m[1].decode(), value))
        if m[1] == b"write":
            if first:
                status.append(("first", addr))
                first = False
            if addr in (high_trial.IMG, 0x15007F00, 0x1500AF00):
                writes.append((addr, value))
            if addr == high_trial.IMG:
                status.append(("publish", value))
            if addr == TRIGGER:
                status.append(("trigger", value))
            if addr == 0x14006000 and value == 7:
                first = True
                status.append(("scan", 7))
                pending = [(0x14004008, 0), (0x14004D50, 12), (0x14004D50, 0)]
    sources = [(high_trial.IMG, OUTPUT), (0x15007F00, high_trial.STAGING), (0x1500AF00, OUTPUT)]
    expected = [("read", 0), ("first", 0x1400D00C), ("read", 0), ("publish", OUTPUT),
                ("trigger", 1), ("read", 1), ("write", 1), ("trigger", 0), ("read", 0),
                ("scan", 7)] * count
    if replay:
        expected += [("replay", TRIGGER, 1), ("replay", TRIGGER, 0), ("read", 1)]
    if pending or status != expected or writes != sources * count:
        raise ValueError("Unexpected WROT ordering")


def _planes(memory):
    size = cross_display.SIZE
    return tuple(memory[a-high_trial.RAM:a-high_trial.RAM+size] for a in (high_trial.STAGING, OUTPUT))


def _session(folder, args, memory, case, count):
    uart, guest = socket.socketpair()
    host, peer = socket.socketpair()
    uart.settimeout(12)
    host.settimeout(3)
    with uart, guest, host, peer, host.makefile("rwb", buffering=0) as wire:
        cmd = [*args, "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={guest.fileno()}", "-serial", "chardev:uart",
               "-chardev", f"socket,id=wire,fd={peer.fileno()}", "-qtest", "chardev:wire",
               "-qtest-log", "/dev/null"]
        with subprocess.Popen(cmd, pass_fds=(guest.fileno(), peer.fileno()), bufsize=0,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            guest.close()
            peer.close()
            try:
                qmp = entry_audit.Monitor(vm, seconds=20).command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected virtual disk")
                panel = panel_trial.VirtualPanel(wire)
                console = commit_trial.Console(uart)
                for prefix in (b"PASS EL0", b"PASS ARM32", b"PASS AO5", f"PASS RAM shelf records={count}".encode()):
                    console.expect(prefix)
                frames = []
                for step, key, response in (("home", b"", b"ROOM Home"), ("open", b"r", b"ROOM Read"),
                                            ("close", b"{", b"POWER standby cover"),
                                            ("wake", b"}", b"POWER resumed")):
                    if step == case:
                        before = _planes(memory)
                        if before[0] != before[1] or panel.reg(STATUS) != 0:
                            raise RuntimeError("Unconfirmed prior transfer")
                        # Repeat the model's last programmed copy, then leave
                        # its real completion latch pending for the reader.
                        panel.reg(TRIGGER, 1)
                        panel.reg(TRIGGER, 0)
                        if panel.reg(STATUS) != 1 or _planes(memory) != before:
                            raise RuntimeError("Failed to establish a stale completion")
                        console.expect(b"ERROR display unconfirmed\n", key)
                        break
                    line = console.line(key)
                    if line.startswith(b"INKSAVE1 0 1 ") and step in ("home", "open"):
                        line = console.line()
                    if not line.startswith(response):
                        raise RuntimeError(f"Unexpected virtual response at {step}: {line[:45]!r}")
                    frames.append(high_trial._screen(qmp, memory, folder / "panel.ppm",
                                                     asleep=step == "close", mdp=True))
                else:
                    if len({f["y8"] for f in frames}) != 3 or frames[1] != frames[3]:
                        raise RuntimeError("Wake failed to restore the page")
                    console.expect(b"DONE micro\n", b"q")
                if vm.wait(timeout=5) or console.pending or uart.recv(1):
                    raise RuntimeError("Unexpected output after final frame")
                if case != "control" and _planes(memory) != before:
                    raise RuntimeError("Guest reused stale DMA buffers")
            finally:
                if vm.poll() is None:
                    vm.kill()
    return frames


def run(qemu):
    import amaro
    tree, books = compile_tree(DTS), records()
    shelf = ram_shelf.pack(books)
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    atlas, _ = amaro.room.fonts(amaro.OUT)
    reader = amaro.compile_micro("high-ram,bellatrix-mdp", atlas=atlas, offline=True)
    ram_map.validate(tree, reader, len(shelf), iomem=IOMEM, high=True, bellatrix=True)
    results = {}
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as temp:
        root = Path(temp).absolute()
        launcher = root / "launcher"
        compare_bellatrix.launcher(launcher, high=True)
        base = [str(Path(qemu).resolve(strict=True)), "-M",
                "mt8113-bellatrix4,board=amaro,device-profile=production,memory-backend=memory",
                "-m", "1G", "-accel", "tcg", "-nodefaults", "-no-reboot", "-bios", launcher]
        for name, contents, addr in (("reader.elf", reader, None), ("tree", tree, ram_map.DTB),
                                     ("shelf", shelf, ram_map.SHELF_START)):
            (root / name).write_bytes(contents)
            base += ram_shelf._loader(root / name, addr)
        for case in ("control", "open", "close", "wake"):
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                folder = Path(tmp)
                trace, ram = folder / "trace", folder / "ram"
                args = [*base, "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                        + str(ram).replace(",", ",,") + ",share=on",
                        "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
                with ram.open("x+b") as stream:
                    stream.truncate(1 << 30)
                    with mmap.mmap(stream.fileno(), 0) as memory:
                        frames = _session(folder, args, memory, case, len(books))
                if readiness.trace_counts(trace)["mmc"]:
                    raise RuntimeError("Unexpected card access")
                check_trace(trace.read_bytes(), case)
                if case == "control":
                    reference = frames
                if len(frames) != CASES[case] or frames != reference[:CASES[case]]:
                    raise RuntimeError("Unexpected confirmed frames")
                results[case] = dict(confirmed=len(frames), fault=case != "control",
                                     unchanged_after_fault=True if case != "control" else None)
    return dict(simulation="passed", synthetic=True, hardware_ready=False, mmc_events=0,
                display_power_verified=False, recovery="unverified", cases=results,
                plane_bytes=cross_display.SIZE, reader_sha256=hashlib.sha256(reader).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
