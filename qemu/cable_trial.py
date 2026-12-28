"""Check power-only startup and opt-in book import on the virtual ARM32 reader."""
import argparse
import hashlib
import json
from pathlib import Path
import select
import socket
import struct
import subprocess
import tempfile

from . import connector_admission, detector_trace, entry_audit, pmic_trial, ram_map, ram_shelf, usb_books, usb_live, usb_view

CONNECTOR = 0x42011000
DMA, DMA_SIZE = 0x42000000, 65536
POWERED = "PMIC external=true mv=4000 temp_deci_c=250 mode=Discharging"
UNPOWERED = "PMIC external=false mv=4000 temp_deci_c=250 mode=Discharging"
CHANGED = b"\x80"


def _quiet(link):
    # The private peer stays open throughout boot, standby and denial. Any
    # unsolicited READY remains queued, even if the guest has since stopped.
    if select.select([link], [], [], 0)[0]:
        raise RuntimeError("Unexpected USB response outside the permitted transfer")


def _expect(console, expected, *, prefix=False):
    line = console.readline(512)
    if not line.endswith(b"\n"):
        raise RuntimeError("Missing or truncated guest response")
    text = line.decode().rstrip("\r\n")
    if not (text.startswith(expected) if prefix else text == expected):
        raise RuntimeError(f"Expected {expected!r}, got {text!r}")
    return text


def _next_chunk(data, chunks):
    """Continue a paused append with a valid frame from the original sender."""
    start = chunks * usb_books.CHUNK
    payload = data[start:start + usb_books.CHUNK]
    if len(payload) != usb_books.CHUNK:
        raise ValueError("Missing continuation frame")
    crc, = struct.unpack_from("<I", data, 16)
    return (usb_books.GUEST + usb_books.HOST + usb_books.TYPE
            + struct.pack("<BBIII", 1, 0x80, start, len(data), crc) + payload)


def _exercise(folder, qmp, uart, console, link, host, wire, original, data, case):
    device = pmic_trial.primary(qmp)
    detector = usb_view.detector(qmp)

    def qtest(command):
        host.sendall((command + "\n").encode())
        if wire.readline(128) != b"OK\n":
            raise RuntimeError("Virtual connector or PMIC update failed")

    def cable(word):
        qtest(f"writel {CONNECTOR:#x} {word:#x}")

    def replug(word, external):
        cable(0)
        qtest(f"set_irq_in {device} vbus 0 {int(external)}")
        qtest(f"set_irq_in {detector} vbus 0 {int(external)}")
        cable(word)
        uart.sendall(CHANGED)

    def expect(expected, key=b"", *, prefix=False):
        if key:
            uart.sendall(key)
        return _expect(console, expected, prefix=prefix)

    standby_external = []

    def observe_power(expected, key=b""):
        reading = expect(expected, key)
        standby_external.append(reading == POWERED)

    def screen():
        path = (folder / "panel.ppm").absolute()
        qmp("screendump", filename=str(path), format="ppm")
        return path.read_bytes()

    def check(address, expected):
        path = (folder / "bank.bin").absolute()
        qmp("pmemsave", val=address, size=len(expected), filename=str(path))
        if path.read_bytes() != expected:
            raise RuntimeError(f"Unexpected virtual memory contents at {address:#x}")

    records = (len(original) - ram_shelf.HEADER) // ram_shelf.PAGE
    for message in ("PASS EL0 translation ", "PASS ARM32 SVC ", "PASS AO5 timer=13000000 "):
        expect(message, prefix=True)
    expect(f"PASS RAM shelf records={records}")
    expect("ROOM Home page=1 ", prefix=True)
    _quiet(link)
    check(ram_map.SHELF_START, original)
    check(ram_map.APPEND_START, bytes(ram_shelf.CAPACITY))
    check(DMA, bytes(DMA_SIZE))
    expect("ROOM Read page=1 ", b"r", prefix=True)
    expect("ROOM Read page=2 ", b"n", prefix=True)
    marked = expect("ROOM Read page=2 ", b"b", prefix=True)
    if " marks=1 " not in marked or not marked.endswith(" book=1"):
        raise RuntimeError("Missing original bookmark")
    page = screen()
    home = "ROOM Home page=2 "
    expect(home, b"h", prefix=True)
    denied = []

    def deny(reason, word, mode):
        cable(word)
        expect(f"USB denied {mode}", b"U")
        expect(home, prefix=True)
        _quiet(link)
        denied.append(reason)

    success = case == "consent"
    if success:
        deny("detached", 0x5a430100, "offline")
        deny("no_power", 0x5a430202, "blocked")
    qtest(f"set_irq_in {device} vbus 0 1")
    if case == "busy":
        # Establish a working detector, then simulate another owner of
        # I2C0 DMA. Clearing that bit must not revive the retired service.
        qtest(f"set_irq_in {detector} vbus 0 0")
        deny("offline_detector", 0x5a430102, "blocked")
        qtest(f"set_irq_in {detector} vbus 0 1")
        retry = screen()
        qtest("writel 0x11000088 1")
        deny("dma_busy", 0x5a430202, "detector-fault")
        if screen() == retry:
            raise RuntimeError("Reader still offers a retry after a detector fault")
        check(0x11000088, struct.pack("<I", 1))
        qtest("writel 0x11000088 0")
        cable(0x5a430302)
        check(0x11000088, bytes(4))
        check(DMA, bytes(DMA_SIZE))
        check(ram_map.APPEND_START, bytes(ram_shelf.CAPACITY))
        check(ram_map.SHELF_START, original)
        if expect("ROOM Read page=", b"Ur", prefix=True) != marked or screen() != page:
            raise RuntimeError("Detector failure changed original page or bookmark")
        _quiet(link)
        return dict(denied=denied, books=1, chunks=0, original_page=2, original_marks=1,
                    original_unchanged=True, scratch_verified_bytes=DMA_SIZE,
                    candidate_untouched=True, retry_disabled=True, new_book_open=False)
    if success:
        deny("power_only", 0x5a430301, "power-only")
        deny("wet", 0x5a430404, "blocked")
        deny("unknown", 0x5a430505, "blocked")
        deny("invalid_generation", 0x5a430002, "blocked")
        qtest(f"set_irq_in {detector} vbus 0 0")
        deny("detector_off", 0x5a430602, "blocked")
        qtest(f"set_irq_in {detector} vbus 0 1")
        deny("port_mismatch", 0x5a430703, "blocked")
        cable(0x5a430802)  # Standard downstream port
        awake = screen()
        observe_power(POWERED, b"z")
        expect("POWER standby key")
        asleep = screen()
        replug(0x5a430900, False)
        observe_power(UNPOWERED)
        expect("POWER connector refreshed")
        if screen() == asleep:
            raise RuntimeError("Stale power reading in standby")
        replug(0x5a430a02, True)
        observe_power(POWERED)
        expect("POWER connector refreshed")
        if screen() != asleep:
            raise RuntimeError("Reconnecting changed the standby screen")
        _quiet(link)
        # The virtual BD71828 still reports discharging. This separate
        # synthetic charging notification must redraw without resuming.
        # A repeated connector event must not redraw or consume this key.
        expect(POWERED, CHANGED + b"]")
        expect("POWER simulated Charging")
        if asleep == awake or screen() == asleep:
            raise RuntimeError("Missing standby or supply redraw")
        expect("POWER resumed", b"U")
        if screen() != awake:
            raise RuntimeError("Wake input changed the home screen")
        # Complete another input round trip before tapping Import. This
        # catches a wake key that resumes first and opens USB a moment later.
        if expect("ROOM Read page=", CHANGED + b"r", prefix=True) != marked:
            raise RuntimeError("Wake input changed the selected book")
        expect(home, b"h", prefix=True)
        _quiet(link)
        usb_live.tap(qmp, 704, 828)
    else:
        qtest(f"set_irq_in {detector} vbus 0 1")
        cable(0x5a430102)  # Dry standard downstream port
        _quiet(link)
        uart.sendall(b"U")

    expect("USB receiving books=1")
    chunks = usb_books.transfer(link, data, append=True, fault=None if success else "interrupted")
    if success:
        expect("USB added books=2 total=3")
    else:
        # Sample before the receive deadline. Verify the candidate really
        # contains book data, with its publication magic still withheld.
        qmp("stop")
        end = chunks * usb_books.CHUNK
        if end != ram_shelf.HEADER + usb_books.CHUNK:
            raise RuntimeError("Missing partial book transfer")
        check(ram_map.APPEND_START, bytes(8) + data[8:end])
        if case == "replacement":
            # VBUS, port type and network stay up. Send the next valid
            # chunk so an ordinary receive timeout cannot pass this trial.
            cable(0x5a430202)
        elif case == "link_down":
            uart.sendall(b"{")
            qmp("set_link", name="books", up=False)
        elif case == "power_loss":
            # Queue close and detach while the service owns the candidate.
            # Leave the network up to exercise attachment revocation.
            uart.sendall(b"{")
            replug(0x5a430200, False)
        else:
            raise ValueError("Unknown cable trial")
        qmp("cont")
        if case in ("replacement", "power_loss"):
            link.sendall(_next_chunk(data, chunks))
        expect("USB transfer failed books=1")
    expect(home, prefix=True)
    if case == "link_down":
        expect(POWERED)
        expect("POWER standby cover")
        expect("POWER resumed", b"U}")
        qmp("set_link", name="books", up=True)
    if case == "power_loss":
        observe_power(UNPOWERED)
        expect("POWER standby cover")
        detached = screen()
        _quiet(link)
        # The queued detach already matches the initial standby sample.
        # Reconnect under a closed cover. An import key must be ignored.
        replug(0x5a430302, True)
        observe_power(POWERED)
        expect("POWER connector refreshed")
        if screen() == detached:
            raise RuntimeError("Closed cover did not update its power reading")
        uart.sendall(b"U")
        replug(0x5a430400, False)
        observe_power(UNPOWERED)
        expect("POWER connector refreshed")
        if screen() != detached:
            raise RuntimeError("Cover or power state changed after unplugging")
        _quiet(link)
        expect("POWER resumed", b"}")
    _quiet(link)
    check(DMA, bytes(DMA_SIZE))
    check(ram_map.APPEND_START, data if success else bytes(ram_shelf.CAPACITY))
    check(ram_map.SHELF_START, original)
    # A denied request preserved the one opportunity to receive. A
    # completed or aborted request must have permanently retired the task.
    if expect("ROOM Read page=", b"Ur", prefix=True) != marked or screen() != page:
        raise RuntimeError("Original page or bookmark changed")
    count = 3 if success else 1
    expect(f"ROOM Library books={count} ", b"l", prefix=True)
    if success:
        expect("ROOM Home page=1 ", b"2", prefix=True)
        if not expect("ROOM Read page=1 ", b"r", prefix=True).endswith(" book=2"):
            raise RuntimeError("Could not open the newly added book")
    _quiet(link)
    result = dict(denied=denied, books=count, chunks=chunks, original_page=2, original_marks=1,
                  original_unchanged=True, scratch_verified_bytes=DMA_SIZE,
                  cleared_candidate_bytes=0 if success else ram_shelf.CAPACITY,
                  standby=case != "replacement", new_book_open=success)
    if standby_external:
        result["standby_external"] = standby_external
    return result


def _observe(folder, args, original, data, case):
    uart, serial = socket.socketpair()
    link, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    host, guest = socket.socketpair()
    uart.settimeout(12)
    host.settimeout(5)
    with (uart, serial, link, peer, host, guest, uart.makefile("rb", buffering=0) as console,
          host.makefile("rb") as wire):
        trace = folder / (case + ".i2c")
        cmd = [*args, "-trace", "enable=i2c_*,file=" + str(trace).replace(",", ",,"), "-no-shutdown", "-display", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={serial.fileno()}", "-serial", "chardev:uart",
               "-netdev", f"socket,id=books,fd={peer.fileno()}", "-global", "mt8113.netdev=books",
               "-chardev", f"socket,id=wire,fd={guest.fileno()}", "-qtest", "chardev:wire",
               "-qtest-log", "/dev/null"]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                              pass_fds=(serial.fileno(), peer.fileno(), guest.fileno())) as vm:
            serial.close()
            peer.close()
            guest.close()
            try:
                monitor = entry_audit.Monitor(vm, seconds=100)
                qmp = monitor.command
                if qmp("query-block"):
                    raise RuntimeError("Unexpected virtual storage")
                result = _exercise(folder, qmp, uart, console, link, host, wire, original, data, case)
                if qmp("query-block") or monitor.resets:
                    raise RuntimeError("Unexpected block device or reset")
                qmp("quit")
                if vm.wait(timeout=5):
                    raise RuntimeError("Guest shutdown failed")
                # Two reads of the detector state per permitted transfer,
                # separated by a completed progress-screen refresh.
                samples = [False, True, True, True] if case == "consent" else [True, True]
                if case == "busy":
                    samples = [False]
                result["i2c"] = detector_trace.validate(trace, samples)
                return result
            finally:
                if vm.poll() is None:
                    vm.kill()


def run(folder, qemu):
    import amaro
    args, data, kernel = usb_books.prepare(folder, qemu, amaro.DEMO_SHELF, power=True, cable=True)
    admission = connector_admission.run(folder, kernel)
    original = usb_live.prefix(data, 1)
    path = folder / "initial.bin"
    with path.open("xb") as stream:
        stream.write(original)
    args = [*args, *ram_shelf._loader(path, ram_map.SHELF_START)]
    cases = {case: _observe(folder, args, original, data, case)
             for case in ("consent", "replacement", "link_down", "power_loss", "busy")}
    return dict(simulation="passed", hardware_ready=False, reader_sha256=hashlib.sha256(kernel).hexdigest(),
                resets=0, block_devices=0, packets_before_consent=0, admission=admission, **cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(Path(work), opts.qemu), indent=2))
