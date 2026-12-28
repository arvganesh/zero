"""Exercise only Bellatrix4's virtual battery input, with no block devices."""
import argparse
import hashlib
import json
from itertools import zip_longest
from pathlib import Path
import re
import socket
import subprocess
import tempfile

from . import cross_display, entry_audit, readiness

I2C1, DMA1 = 0x10019000, 0x11000100
I2C2, DMA2 = 0x1001e000, 0x11000180
TX, RX = 0x41a02000, 0x41a02040
ACCESS = re.compile(rb"memory_region_ops_(read|write) cpu 0 mr 0x[0-9a-f]+ "
                    rb"addr 0x([0-9a-f]+) value 0x([0-9a-f]+) size ([24]) name '(mtk-i2c(?:\.dma)?)'")


def primary(qmp):
    parent = "/machine/unattached"
    found = []
    for obj in qmp("qom-list", path=parent):
        if obj["type"] == "child<bd71828>":
            path = parent + "/" + obj["name"]
            if qmp("qom-get", path=path, property="address") == 0x4b:
                found.append(path)
    if len(found) != 1:
        raise RuntimeError("Expected one primary virtual BD71828")
    return found[0]


def transaction(address, pointer, *response):
    return [f"i2c_event start(addr:{address:#04x})",
            f"i2c_send send(addr:{address:#04x}) data:{pointer:#04x}",
            f"i2c_event start_async(addr:{address:#04x})",
            *(f"i2c_recv recv(addr:{address:#04x}) data:{byte:#04x}" for byte in response),
            f"i2c_event finish(addr:{address:#04x})"]


def _events(lines):
    """Preserve the order across controller accesses, DMA and bus callbacks."""
    for line in lines:
        if line.startswith(b"i2c_"):
            yield line.decode("ascii", errors="replace")
            continue
        match = re.search(rb" addr 0x([0-9a-fA-F]+) ", line)
        if not match:
            raise RuntimeError("Malformed Bellatrix MMIO event")
        address = int(match[1], 16)
        page = address & ~0xfff
        if page not in (I2C1, I2C2, 0x11007000, 0x11000000) and b"mtk-i2c" not in line:
            continue
        access = ACCESS.fullmatch(line)
        dma = page == 0x11000000
        if (not access or access[4] != (b"4" if dma else b"2")
                or access[5] != (b"mtk-i2c.dma" if dma else b"mtk-i2c")):
            raise RuntimeError("Unexpected I2C MMIO width, processor or region")
        yield access[1].decode(), address, int(access[3], 16)


def _writes(base, *pairs):
    return [("write", base + offset, value) for offset, value in pairs]


def _expected():
    # The only other transfers in this UART-driven trial identify the touch
    # chip on bus 2. Include them so a stray DMA submission cannot hide there.
    idle = [("read", DMA1 + 8, 0), ("read", I2C1 + 0x24, 0), ("read", I2C1 + 0xc, 0)]
    yield from idle
    yield "write", I2C2 + 8, 0
    for pointer, value in ((0xa3, 0x54), (0x9f, 0x52)):
        yield "read", DMA2 + 8, 0
        yield "read", I2C2 + 0xc, 0
        yield from _writes(I2C2, (0x10, 0x33e), (4, 0x70), (0x38, 1), (8, 15),
                           (0x14, 1), (0x6c, 1), (0x18, 2))
        yield from _writes(DMA2, (0, 0), (0x18, 0), (0x54, 0), (0x58, 0),
                           (0x1c, 0x41a01000), (0x20, 0x41a01040), (0x24, 1), (0x28, 1), (8, 1))
        yield "write", I2C2 + 0x24, 1
        yield from transaction(0x38, pointer, value)
        yield "read", I2C2 + 0xc, 1
        yield from _writes(I2C2, (8, 0), (0xc, 1))
        yield "write", DMA2 + 8, 0
        yield "read", I2C2 + 0xc, 0
        yield "read", DMA2 + 8, 0

    # Bellatrix completes synchronously on START and retains both enable
    # bits. Require a clean readback before each arm and after every stop.
    for external in (0, 1, 0):
        for pointer, *reply in ((0x67, 0x30), (0x68, external), (0x65, 0), (0x6c, 0),
                                (0x8c, 0x0f, 0xa0), (0xa1, 0x0a, 0xf0)):
            yield from idle
            yield from _writes(I2C1, (8, 0), (0x38, 1), (0x10, 0x33e), (4, 0x96),
                               (0x14, 1), (0x6c, len(reply)), (0x18, 2))
            yield from _writes(DMA1, (0x18, 0), (0x54, 0), (0x58, 0),
                               (0x1c, TX), (0x20, RX), (0x24, 1), (0x28, len(reply)))
            yield from idle
            yield "write", DMA1 + 8, 1
            yield "read", DMA1 + 8, 1
            yield "write", I2C1 + 0x24, 1
            yield from transaction(0x4b, pointer, *reply)
            yield "read", I2C1 + 0xc, 1
            yield "read", I2C1 + 0x24, 1
            yield "read", DMA1 + 8, 1
            yield "write", I2C1 + 0x24, 0
            yield "write", DMA1 + 8, 0
            yield "write", I2C1 + 0xc, 1
            yield from idle


def bus_check(trace):
    if not 0 < trace.stat().st_size <= 16 << 20:
        raise RuntimeError("Missing or oversized power trace")
    lines = trace.read_bytes().splitlines()
    writes = []
    for i, (event, expected) in enumerate(zip_longest(_events(lines), _expected()), 1):
        if event != expected:
            raise RuntimeError(f"Unexpected I2C or DMA operation at event {i}")
        if isinstance(event, tuple) and event[0] == "write":
            writes.append(event)
    mmio = trace.with_suffix(".mmio")
    mmio.write_bytes(b"\n".join(line for line in lines if not line.startswith(b"i2c_")))
    if readiness.trace_counts(mmio)["mmc"]:
        raise RuntimeError("Virtual storage controller accessed during power trial")
    return dict(tx=TX, rx=RX, arms=writes.count(("write", DMA1 + 8, 1)),
                stops=writes.count(("write", DMA1 + 8, 0)),
                rx_bytes=sum(value for _, address, value in writes if address == DMA1 + 0x28))


def check_frames(frames):
    start, end = 1300*1272, 1370*1272
    off, on, unplugged = frames
    if (off != unplugged or off == on or len(off) != cross_display.SIZE or len(on) != len(off)
            or off[:start] != on[:start] or off[end:] != on[end:]):
        raise RuntimeError("Unexpected standby screen change outside the power input label")


def observe(args, folder):
    trace, events = folder / "bus.log", folder / "events"
    events.write_text("memory_region_ops_*\ni2c_event\ni2c_send\ni2c_send_async\ni2c_recv\n")
    spec = "events=" + str(events).replace(",", ",,") + ",file=" + str(trace).replace(",", ",,")
    uart, guest = socket.socketpair()
    host, peer = socket.socketpair()
    for channel in (host, uart):
        channel.settimeout(5)
    with uart, guest, host, peer, uart.makefile("rb") as console, host.makefile("rb") as wire:
        cmd = [*args, "-display", "none", "-nic", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={guest.fileno()}", "-serial", "chardev:uart",
               "-chardev", f"socket,id=wire,fd={peer.fileno()}", "-qtest", "chardev:wire",
               "-qtest-log", "/dev/null", "-trace", spec]

        def expect(prefix, exact=False):
            line = console.readline(512).decode().strip()
            if not line.startswith(prefix) or (exact and line != prefix):
                raise RuntimeError(f"Expected {prefix}, received {line!r}")

        def screen():
            path = folder / "status.ppm"
            qmp("screendump", filename=str(path.absolute()), format="ppm")
            return cross_display.luminance(path.read_bytes())

        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                              pass_fds=(guest.fileno(), peer.fileno())) as vm:
            guest.close()
            peer.close()
            try:
                qmp = entry_audit.Monitor(vm, seconds=40).command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected virtual block device")
                device = primary(qmp)
                for prefix in ("PASS EL0 translation", "PASS ARM32 SVC", "PASS AO5 timer=13000000",
                               "PASS RAM shelf records=", "ROOM Home page=1"):
                    expect(prefix)
                uart.sendall(b"r")
                expect("ROOM Read page=1")
                before = screen()
                frames = []
                for i, external in enumerate((False, True, False)):
                    if i:
                        host.sendall(f"set_irq_in {device} vbus 0 {int(external)}\n".encode())
                        if wire.readline(128) != b"OK\n":
                            raise RuntimeError("Virtual VBUS input unavailable")
                    uart.sendall(b"{")
                    expect(f"PMIC external={str(external).lower()} mv=4000 temp_deci_c=250 mode=Discharging", exact=True)
                    expect("POWER standby cover")
                    frames.append(screen())
                    if i == 1:
                        qmp("screendump", filename=str((folder / "connected.png").absolute()), format="png")
                    uart.sendall(b"n}")
                    expect("POWER resumed")
                    if before != screen():
                        raise RuntimeError("Changed page on virtual cover wake")
                qmp("quit")
                if vm.wait(timeout=4):
                    raise RuntimeError("Emulator failed to exit")
            finally:
                if vm.poll() is None:
                    vm.kill()
    return frames, bus_check(trace)


def run(folder, second_qemu):
    import amaro
    amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
    args, kernel, _ = cross_display.bellatrix_args(folder, second_qemu, power=True)
    frames, dma = observe(args, folder)
    check_frames(frames)
    from . import pmic_admission
    return dict(admission=pmic_admission.run(folder, kernel),
                hardware_ready=False, simulation="passed", pmic_reads=18, pmic_data_writes=0, pmic_dma=dma,
                mmc_events=0, cover_restores=3, external=[False, True, False], voltage_mv=4000,
                temperature_deci_c=250, mode="Discharging", kernel_sha256=hashlib.sha256(kernel).hexdigest(),
                standby_sha256=[hashlib.sha256(f).hexdigest() for f in frames])


if __name__ == "__main__":
    import amaro
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True, help="Independent Bellatrix4 emulator")
    parser.add_argument("--screen", type=Path, help="Save the connected standby screen to a new PNG file")
    opts = parser.parse_args()
    amaro.OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        report = run(Path(tmp), opts.qemu)
        if opts.screen:
            with opts.screen.open("xb") as destination:
                destination.write((Path(tmp) / "connected.png").read_bytes())
        print(json.dumps(report, indent=2))
