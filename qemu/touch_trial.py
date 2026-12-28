"""One-shot touchscreen fault trials on the diskless ARM32 reader in QEMU."""
import hashlib
from pathlib import Path
import re
import socket
import subprocess
import tempfile

from . import cross_display, entry_audit, native_image, ram_map, ram_shelf

# Transfer 1 and 2 identify the controller. A tap is 3 (down), 4 (up).
CASES = {
    "control": (None, 0),
    "wrong_chip": ("wrong-id", 2),
    "probe_nack": ("nack", 1),
    "probe_timeout": ("timeout", 2),
    "release_nack": ("nack", 4),
    "release_timeout": ("timeout", 4),
    "release_short": ("short", 4),
    "release_bad_slot": ("bad-report", 4),
    "standby_nack": ("nack", 3),
}
WARN = b"WARN touch offline\n"


def check_trace(path, expected):
    from .readiness import trace_counts
    if trace_counts(path)["mmc"]:
        raise RuntimeError("Unexpected storage activity during touch fault")
    # Check CPU writes only. Require exactly one DMA arm per I2C transaction,
    # distinct private TX/RX buffers, and teardown before any further use.
    starts = arms = 0
    masked = False
    regs = {}
    for row in path.read_bytes().splitlines():
        match = re.search(rb"memory_region_ops_write cpu 0 .*?addr 0x([0-9a-f]+) value 0x([0-9a-f]+) ", row)
        if not match:
            continue
        addr, value = (int(v, 16) for v in match.groups())
        if addr in (0x1000b0c0, 0x1000b100) and value & (1 << 15):
            masked = addr == 0x1000b0c0
        if addr == 0x11000188 and value == 1:
            if not masked or regs.get(addr, 0) or arms != starts:
                raise RuntimeError("Unmasked or overlapping input DMA")
            arms += 1
        regs[addr] = value
        if addr == 0x1001e024 and value == 1:
            starts += 1
            if (arms != starts or regs.get(0x11000188) != 1 or
                    regs.get(0x1100019c) != 0x41a01000 or regs.get(0x110001a0) != 0x41a01040 or
                    regs.get(0x110001a4) != 1 or regs.get(0x110001a8) != (1 if starts <= 2 else 21)):
                raise RuntimeError("Unexpected DMA setup")
    if (starts != expected or arms != expected or regs.get(0x11000188) != 0 or
            regs.get(0x1001e008) != 0 or not masked):
        raise RuntimeError(f"Unexpected transfer count or pending input operation ({starts}/{expected})")


def exercise(args, root, name):
    if "-kernel" not in args or any(opt in args for opt in ("-drive", "-blockdev", "-bios", "-sd")):
        raise ValueError("Touch trials require a direct diskless launch")
    fault, ordinal = CASES[name]
    online = fault in (None, "bad-report")
    options = (["-global", "amaro-touch.fault=" + fault, "-global",
                f"amaro-touch.fault-on={ordinal}"] if fault else [])
    trace, ppm = root / (name + ".log"), root / "screen.ppm"
    uart, guest = socket.socketpair()
    uart.settimeout(7)
    with uart, guest, uart.makefile("rb") as console:
        fd = guest.fileno()
        cmd = [*args, *options, "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart",
               "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]

        def expect(prefix):
            line = console.readline(1024)
            if not line.startswith(prefix):
                raise RuntimeError(f"{name} expected {prefix!r}, got {line[:72]!r}")

        def tap():
            for down in (True, False):
                qmp("input-send-event", events=[
                    {"type": "abs", "data": {"axis": "x", "value": 27000}},
                    {"type": "abs", "data": {"axis": "y", "value": 16000}},
                    {"type": "btn", "data": {"button": "left", "down": down}},
                ])

        def frame():
            qmp("screendump", filename=str(ppm.absolute()), format="ppm")
            plane = cross_display.luminance(ppm.read_bytes())
            if min(plane) >= 128:
                raise RuntimeError("Blank touch trial frame")
            return hashlib.sha256(plane).digest()

        with subprocess.Popen(cmd, pass_fds=(fd,), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, bufsize=0) as vm:
            guest.close()
            try:
                qmp = entry_audit.Monitor(vm, seconds=25).command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected storage in touch trial")
                for marker in (b"PASS EL0", b"PASS ARM32", b"PASS AO5"):
                    expect(marker)
                if 0 < ordinal <= 2:
                    expect(WARN)
                expect(b"PASS RAM shelf records=")
                expect(b"ROOM Home page=1 ")
                uart.sendall(b"r")
                expect(b"ROOM Read page=1 ")
                first = frame()
                if ordinal == 4:
                    tap()
                    if not online:
                        expect(WARN)
                if online:
                    # On an invalid report only the second, valid tap can turn.
                    tap()
                    expect(b"ROOM Read page=2 ")
                    second = frame()
                elif ordinal != 3:
                    tap()  # No new bus request is allowed after a transport fault.
                uart.sendall(b"z")
                expect(b"POWER standby key")
                cover = frame()
                if ordinal == 3:
                    tap()
                    expect(WARN)
                    if frame() != cover:
                        raise RuntimeError("Failed contact disturbed standby")
                uart.sendall(b"n")
                expect(b"POWER resumed")
                if frame() != (second if online else first):
                    raise RuntimeError("Wrong page restored after touch fault")
                if not online:
                    tap()
                    uart.sendall(b"n")
                    expect(b"ROOM Read page=2 ")
                    second = frame()
                uart.sendall(b"q")
                expect(b"DONE micro\n")
                if vm.wait(timeout=3) or console.read(1):
                    raise RuntimeError("Unexpected exit after touch trial")
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=2)
    if len({first, second, cover}) != 3:
        raise RuntimeError("Missing page change or standby frame")
    starts = 6 if fault == "bad-report" else ordinal or 4
    check_trace(trace, starts)
    return (first, second), dict(transfers=starts, navigation="touch" if online else "uart",
                                 restored_page=2 if online else 1)


def run(folder, args):
    root = folder.absolute()
    elf = root / "reader.elf"
    loaders = (ram_shelf._loader(elf) + ram_shelf._loader(root / "tree.dtb", ram_map.DTB)
               + ram_shelf._loader(root / "shelf.bin", ram_map.SHELF_START))
    pos = args.index(loaders[1]) - 1
    if args[pos:pos+len(loaders)] != loaders:
        raise ValueError("Expected diskless reader and test shelf")
    image = native_image.audit_file(elf, ram_shelf=True)
    cases = {}
    with tempfile.TemporaryDirectory(dir=root) as temp:
        for name in CASES:
            pages, cases[name] = exercise(args, Path(temp), name)
            if name == "control":
                control = pages
            elif pages != control:
                raise RuntimeError(f"Touch fault changed a book frame in {name}")
    return dict(simulation="passed", hardware_ready=False, reader_sha256=image["sha256"],
                mmc_events=0, cases=cases)
