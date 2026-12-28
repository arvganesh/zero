"""Send an EPUB shelf to the simulated ARM32 reader over a private USB ECM link."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import zlib

from . import compare_bellatrix, entry_audit, fault_record, ram_map, ram_shelf, room

HOST, GUEST = b"\x02ZERO\x02", b"\x02ZERO\x01"
TYPE = b"\x88\xb5ZB01"
CHUNK = 1024


def invalid_catalog(data):
    # Preserve the transport and record checksums but give the final book
    # a reference to a page outside its first layout.
    bad = bytearray(data)
    count, = struct.unpack_from("<H", data, ram_shelf.HEADER+8)
    if not 1 <= count <= 32:
        raise ValueError("Missing USB book index")
    last, = struct.unpack_from("<H", data, ram_shelf.HEADER+10+2*(count-1))
    offset = ram_shelf.HEADER + (last+1)*ram_shelf.PAGE
    if offset+2 > len(bad):
        raise ValueError("Missing final book")
    struct.pack_into("<H", bad, offset, 0)
    struct.pack_into("<I", bad, 16, zlib.crc32(memoryview(bad)[ram_shelf.HEADER:]))
    return bad


class _Retry(Exception):
    """The receiver issued READY for a later attempt on this same link."""


def deliver(link, data, *, append=False, ready=None):
    """Restart at byte zero only on a precise, newer receiver request."""
    attempt = 0
    while True:
        try:
            return transfer(link, data, attempt=attempt, append=append, ready=ready,
                            resume=True, started=attempt!=0)
        except _Retry as signal:
            attempt, = signal.args


def transfer(link, data, *, fault=None, attempt=0, ready=None, append=False,
             resume=False, started=False):
    """Use a private datagram pair exclusively. No interfaces, ports or IP."""
    if (not ram_shelf.HEADER < len(data) <= ram_shelf.CAPACITY or
            (len(data)-ram_shelf.HEADER) % ram_shelf.PAGE or data[:8] != ram_shelf.MAGIC):
        raise ValueError("Expected one bounded RAM shelf")
    if type(attempt) is not int or not 0 <= attempt <= 2 or (fault=="stale" and not attempt):
        raise ValueError("Invalid USB attempt")
    if append:
        attempt |= 0x80
    if fault == "catalog":
        data = invalid_catalog(data)
    crc = zlib.crc32(memoryview(data)[ram_shelf.HEADER:])
    if struct.unpack_from("<I", data, 16)[0] != crc:
        raise ValueError("Invalid shelf checksum")
    if fault not in (None, "interrupted", "corrupt", "stale", "oversized", "catalog", "disconnect",
                     "rewrite", "boot_frame"):
        raise ValueError("Unknown USB trial")
    if fault in ("rewrite", "boot_frame") and not append:
        raise ValueError("Unknown USB trial")
    deadline = time.monotonic() + 75

    def expect(kind, position, size, checksum):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("USB import exceeded the session deadline")
        link.settimeout(min(left, 6))
        expected = HOST + GUEST + TYPE + struct.pack("<BBIII", kind, attempt, position, size, checksum)
        reply = link.recv(1515)
        if reply != expected.ljust(60, b"\0"):
            if resume:
                for next_id in range(attempt+1, (0x80 if append else 0)+3):
                    if reply == HOST + GUEST + TYPE + bytes([0, next_id]) + bytes(40):
                        raise _Retry(next_id & 0x7f)
            raise RuntimeError(f"Unexpected USB acknowledgement for byte {position}")

    if not started:
        expect(0, 0, 0, 0)
    if ready:
        ready()
    for start in range(0, len(data), CHUNK):
        end = start + CHUNK
        header = GUEST + HOST + TYPE + struct.pack("<BBIII", 1, attempt, start, len(data), crc)
        frame = header + data[start:end]
        if fault == "corrupt" and end == len(data):
            # Preserve the record terminator. Only the complete CRC can detect this.
            frame = frame[:-2] + bytes([frame[-2] ^ 1, frame[-1]])
        if fault == "boot_frame":
            frame = frame[:19] + bytes([attempt & 0x7f]) + frame[20:]
        if fault == "stale":
            frame = frame[:19] + bytes([attempt-1]) + frame[20:]
        if fault == "oversized":
            frame = frame.ljust(1515, b"\0")
        if link.send(frame) != len(frame):
            raise RuntimeError("Incomplete USB datagram")
        if fault in ("boot_frame", "stale", "oversized") or (fault in ("corrupt", "catalog", "rewrite") and end == len(data)):
            return end // CHUNK
        expect(3 if end == len(data) else 2, end, len(data), crc)
        if fault in ("interrupted","disconnect") and end == ram_shelf.HEADER + CHUNK:
            return end // CHUNK
    return len(data) // CHUNK


def prepare(folder, qemu, books, *, power=False, cable=False):
    if cable and not power:
        raise ValueError("Cable checks require the virtual battery")
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    atlas, metrics = room.fonts(amaro.OUT)
    data = ram_shelf.pack(room.shelf(books, metrics, folder))
    profile = "bellatrix-reader" if power else "bellatrix-usb"
    if cable:
        profile = "bellatrix-cable"
    kernel = amaro.compile_micro(profile, atlas=atlas, offline=True)
    tree = amaro.LIVE_DTB.read_bytes()
    ram_map.validate(tree, kernel, len(data), bellatrix=True, usb=True, power=power, cable=cable)
    image, dtb, launcher = folder/"usb.elf", folder/"tree.dtb", folder/"test.dtb"
    image.write_bytes(kernel)
    dtb.write_bytes(tree)
    compare_bellatrix.launcher(launcher)
    # Only cable mode adds a local baseline shelf separately before launch.
    args = [qemu, "-M", "mt8113-bellatrix4,board=amaro,device-profile=production",
            "-m", "1G", "-accel", "tcg", "-nodefaults", "-no-reboot", "-bios", launcher,
            *ram_shelf._loader(image), *ram_shelf._loader(dtb, ram_map.DTB)]
    return args, data, kernel


def observe(folder, args, data, *, faults=(), screen=None, on_home=None, interactive=False,
            connector=None):
    if connector is not None:
        if faults or not on_home:
            raise ValueError("Cable mode starts with a local shelf")
        initial = folder / "local-shelf.bin"
        with initial.open("xb") as file:
            file.write(data)
        args = [*args, *ram_shelf._loader(initial, ram_map.SHELF_START),
                "-chardev", f"socket,id=connector,fd={connector.fileno()}",
                "-qtest", "chardev:connector", "-qtest-log", os.devnull]
    if len(faults)>3 or None in faults:
        raise ValueError("At most three rejected transfers per virtual boot")
    uart, serial = socket.socketpair()
    link, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    uart.settimeout(10)
    with link, peer, uart, serial, uart.makefile("rb", buffering=0) as console:
        cmd = [*args, "-no-shutdown", "-display", "none", "-qmp", "stdio",
               "-chardev", f"socket,id=uart,fd={serial.fileno()}", "-serial", "chardev:uart",
               "-netdev", f"socket,id=books,fd={peer.fileno()}", "-global", "mt8113.netdev=books"]
        fds = (serial.fileno(), peer.fileno())
        if connector is not None:
            fds += (connector.fileno(),)
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                              pass_fds=fds) as vm:
            serial.close()
            peer.close()
            if connector is not None:
                connector.close()
            try:
                monitor = entry_audit.Monitor(vm, seconds=180 if on_home else 100)
                def qmp(operation, **kw):
                    # Window sessions can stay idle indefinitely. Individual
                    # monitor commands always have a bounded response time.
                    if interactive:
                        monitor.deadline = time.monotonic() + 10
                    return monitor.command(operation, **kw)

                if qmp("query-block"):
                    raise RuntimeError("Unexpected block device")
                def verify_clear(base, length):
                    path = folder / "scratch.bin"
                    qmp("pmemsave", val=base, size=length, filename=str(path.absolute()))
                    if path.read_bytes() != bytes(length):
                        raise RuntimeError(f"Import left stale bytes at {base:#x}")

                def check_empty():
                    verify_clear(ram_map.SHELF_START, ram_shelf.CAPACITY)

                replies = {}
                for attempt, fault in enumerate(faults):
                    replies[fault] = transfer(link, data, fault=fault, attempt=attempt, ready=check_empty)
                    if fault == "disconnect":
                        qmp("set_link", name="books", up=False)
                        time.sleep(.05)
                        qmp("set_link", name="books", up=True)
                if len(faults)==3:
                    if console.readline(512) != b"USB import failed\n":
                        raise RuntimeError("Guest failed to reject interrupted or corrupt USB data")
                    deadline = time.monotonic() + 3
                    while qmp("query-status")["running"]:
                        if time.monotonic() > deadline:
                            raise RuntimeError("Guest failed to stop after import error")
                        time.sleep(.02)
                    path = folder / "rejected.bin"
                    check_empty()
                    verify_clear(0x42000000, 65536)
                    if monitor.resets:
                        raise RuntimeError("Unexpected VM reset on failed transfer")
                    qmp("pmemsave", val=fault_record.ADDRESS, size=16, filename=str(path.absolute()))
                    error = fault_record.decode(path.read_bytes())
                    if not error or error["code"] != 9:
                        raise RuntimeError("Missing USB failure record")
                    qmp("quit")
                    if vm.wait(timeout=5):
                        raise RuntimeError("Failed guest did not exit")
                    return replies, None

                if connector is not None:
                    chunks = 0
                elif faults:
                    chunks = transfer(link, data, attempt=len(faults), ready=check_empty)
                else:
                    chunks = deliver(link, data, ready=check_empty)
                records = (len(data)-ram_shelf.HEADER)//ram_shelf.PAGE
                def expect(prefix):
                    line = console.readline(512).decode().strip()
                    if not line.startswith(prefix):
                        raise RuntimeError(f"Expected {prefix}, got {line!r}")
                for prefix in ("PASS EL0 translation", "PASS ARM32 SVC", "PASS AO5 timer=13000000",
                               f"PASS RAM shelf records={records}", "ROOM Home page=1"):
                    expect(prefix)
                verify_clear(0x42000000, 65536)
                verify_clear(ram_map.APPEND_START, ram_shelf.CAPACITY)
                if monitor.resets:
                    raise RuntimeError("Virtual reader restarted during import")
                result = folder / "received.bin"
                qmp("pmemsave", val=ram_map.SHELF_START, size=len(data), filename=str(result.absolute()))
                if result.read_bytes()!=data:
                    raise RuntimeError("Guest shelf differs from selected books")
                if on_home:
                    on_home(qmp, link, uart, console, verify_clear)
                    verify_clear(0x42000000, 65536)
                    if monitor.resets or qmp("query-block"):
                        raise RuntimeError("Unexpected reset or disk during running import")
                else:
                    uart.sendall(b"\r")
                    expect("ROOM Read page=1")
                if screen is not None:
                    with tempfile.TemporaryDirectory(dir=folder) as capture:
                        image = Path(capture) / "page.png"
                        qmp("screendump", filename=str(image.absolute()), format="png")
                        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                        with os.fdopen(os.open(screen, flags, 0o600), "wb") as dst:
                            dst.write(image.read_bytes())
                qmp("quit")
                if vm.wait(timeout=5):
                    raise RuntimeError("Virtual reader failed to exit")
            finally:
                if vm.poll() is None:
                    vm.kill()
    return replies, chunks


def run(folder, qemu, books=None, *, screen=None):
    import amaro
    args, data, kernel = prepare(folder, qemu, books or amaro.DEMO_SHELF)
    failed, _ = observe(folder, args, data, faults=("corrupt","stale","catalog"))
    drops, recovered = observe(folder, args, data, faults=("disconnect","interrupted"))
    invalid, retried = observe(folder, args, data, faults=("oversized","stale"))
    _, chunks = observe(folder, args, data, screen=screen)
    if recovered != chunks or retried != chunks:
        raise RuntimeError("Retry delivered an incomplete library")
    return dict(simulation="passed", hardware_ready=False, transport="private virtual USB ECM",
                shelf_bytes=len(data), chunks=chunks, matched=True, opened_page=1,
                rejected_after_chunks={"corrupt": failed["corrupt"], "interrupted": drops["interrupted"]},
                same_boot_retries=[drops, invalid], exhausted=failed, resets=0,
                scratch_verified_bytes=65536, slot_verified_bytes=ram_shelf.CAPACITY, block_devices=0,
                kernel_sha256=hashlib.sha256(kernel).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--screen", type=Path, help="Save the simulated first page to a new PNG")
    parser.add_argument("books", nargs="*", type=Path)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(Path(work), opts.qemu, opts.books, screen=opts.screen), indent=2))


if __name__ == "__main__":
    main()
