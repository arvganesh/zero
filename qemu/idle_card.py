"""Check for storage activity in the Bellatrix4 RAM-only startup trial.

The two controls create new sparse raw files, each behind a snapshot.
The CPU stays stopped. Only the second control has QTest send MSDC0
commands. No existing storage path, firmware, or device is accepted.
"""
import io
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile

from . import entry_audit


SIZE = 15_758_000_128
DRIVE = "file=synthetic.raw,format=raw,snapshot=on,if=sd,index=0"
BASE, TOP = 0x11230000, 0x11CD0000
LBA, MARK = 55, 0x54535451
BLOCK = re.compile(rb"blk_co_(preadv|pwritev) blk (0x[0-9a-f]+) bs (0x[0-9a-f]+)"
                   rb" offset ([0-9]+) bytes ([0-9]+) flags 0x0")
MMIO = re.compile(rb"memory_region_ops_(read|write) cpu (-?\d+) mr 0x[0-9a-f]+ "
                  rb"addr 0x([0-9a-f]+) value 0x[0-9a-f]+ size (1|2|4|8) name '([^'\r\n]+)'")


def trace_args(path):
    return ["-trace", "enable=blk_co_p*", "-trace", "enable=memory_region_ops_*",
            "-D", str(path)]


def check_drive(blocks):
    """Reject absent or additional media and any unexpected backing chain."""
    try:
        (drive,) = blocks
        overlay = drive["inserted"]
        image = overlay["image"]
        base = image["backing-image"]
        if (drive["device"] == "sd0" and overlay["active"] is True and overlay["ro"] is False
                and overlay["drv"] == image["format"] == "qcow2"
                and overlay["backing_file_depth"] == 1
                and image["virtual-size"] == base["virtual-size"] == SIZE
                and base["filename"] == overlay["backing_file"] == "synthetic.raw"
                and base["format"] == "raw" and "backing-image" not in base):
            return
    except (KeyError, TypeError, ValueError):
        pass
    raise RuntimeError("Expected a single PW7-size virtual SD snapshot")


def _events(raw):
    # QEMU creates the temporary qcow2 header before the CPU starts. Its
    # backend addresses can be reused. Only these two leading writes are
    # exempt, regardless of the handle used by any later transaction.
    if not raw.endswith(b"\n") or len(raw) > 64 << 20:
        raise RuntimeError("Incomplete or oversized SD trace")

    def lines():
        for row in io.BytesIO(raw):
            if len(row) > 512:
                raise RuntimeError("Oversized trace record")
            yield row[:-1]

    rows = lines()
    backend = None
    for offset, length in ((0, 65536), (65536, 131072)):
        m = BLOCK.fullmatch(next(rows, b""))
        if (not m or m[1] != b"pwritev" or (int(m[4]), int(m[5])) != (offset, length)
                or backend is not None and backend != (m[2], m[3])):
            raise RuntimeError("Unexpected snapshot initialization")
        backend = m[2], m[3]
    for row in rows:
        if m := MMIO.fullmatch(row):
            address, size = int(m[3], 16), int(m[4])
            card = (m[5].startswith(b"mtk-msdc")
                    or any(address < base + 4096 and address + size > base for base in (BASE, TOP)))
            yield "card" if card else "other", (int(m[2]), address, m[5])
        elif m := BLOCK.fullmatch(row):
            yield "block", (m[1], int(m[4]), int(m[5]))
        else:
            raise RuntimeError("Unknown SD or MMIO trace event")


def validate(raw, *, rejected=False):
    """Caller verifies execution separately, particularly on early rejection."""
    active = False
    for event, details in _events(raw):
        if event != "other":
            raise RuntimeError("Storage activity during RAM-only execution")
        if rejected:
            raise RuntimeError("Unexpected MMIO during early rejection")
        active |= details[0] == 0
    if not rejected and not active:
        raise RuntimeError("Missing CPU0 peripheral trace")
    return dict(snapshot_setup_writes=2, guest_block_reads=0, guest_block_writes=0,
                msdc_mmio=0, hardware_ready=False)


def _probe(host, wire):
    def write(reg, value):
        host.sendall(f"writel {BASE + reg:#x} {value:#x}\n".encode())
        if wire.readline(128) != b"OK\n":
            raise RuntimeError("QTest MSDC write failed")

    def read(addr):
        host.sendall(f"readl {addr:#x}\n".encode())
        reply = wire.readline(128)
        if not re.fullmatch(rb"OK 0x[0-9a-f]+\n", reply):
            raise RuntimeError("QTest MSDC read failed")
        return int(reply[3:], 16)

    def status(expected):
        if read(BASE + 12) != expected:
            raise RuntimeError("Unexpected virtual MSDC status")
        write(12, expected)

    def command(op, arg, response):
        # Single-block FIFO transfer, length 512, explicit write direction.
        flags = (512 << 16) | (1 << 11) if op in (17, 24) else 0
        write(0x38, arg)
        write(0x34, op | (response << 7) | flags | ((1 << 13) if op == 24 else 0))
        status(1 << 8)

    # Both register windows must be observable in the QTest trace.
    read(TOP)
    write(0, 4)
    write(0, 9)
    for op, arg, response in ((0, 0, 0), (1, 0x40ff8000, 3), (2, 0, 2),
                              (3, 1 << 16, 1), (9, 1 << 16, 2), (7, 1 << 16, 7)):
        command(op, arg, response)
    for op, word in ((17, 0), (24, MARK), (17, MARK)):
        command(op, LBA, 1)
        for _ in range(128):
            if op == 24:
                write(0x18, word)
            elif read(BASE + 0x1c) != word:
                raise RuntimeError("Virtual SD control readback failed")
        status(1 << 12)


def _control(qemu, probe):
    from . import compare_bellatrix

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        disk = root / "synthetic.raw"
        with disk.open("xb") as stream:
            stream.truncate(SIZE)
        compare_bellatrix.launcher(root / "launcher.dtb")
        host, guest = socket.socketpair()
        host.settimeout(3)
        with host, guest, host.makefile("rb") as wire:
            args = [qemu, "-no-user-config", "-nodefaults", "-display", "none", "-nic", "none",
                    "-no-reboot", "-m", "1G", "-accel", "tcg,thread=multi", "-S",
                    "-M", "mt8113-bellatrix4,board=amaro,device-profile=production",
                    "-bios", "launcher.dtb", "-serial", "null", "-qmp", "stdio",
                    "-chardev", f"socket,id=wire,fd={guest.fileno()}", "-qtest", "chardev:wire",
                    "-qtest-log", "/dev/null", "-drive", DRIVE, *trace_args("trace")]
            with subprocess.Popen(args, cwd=root, env=dict(os.environ, TMPDIR=str(root)),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                                  pass_fds=(guest.fileno(),)) as vm:
                guest.close()
                try:
                    monitor = entry_audit.Monitor(vm, seconds=10)
                    qmp = monitor.command
                    check_drive(qmp("query-block"))
                    if qmp("query-status")["status"] != "prelaunch":
                        raise RuntimeError("Expected stopped SD control")
                    if probe:
                        _probe(host, wire)
                    if qmp("query-status")["status"] != "prelaunch" or monitor.resets:
                        raise RuntimeError("Virtual CPU ran during SD control")
                    qmp("quit")
                    if vm.wait(timeout=5):
                        raise RuntimeError("SD control failed at shutdown")
                finally:
                    if vm.poll() is None:
                        vm.kill()
        with disk.open("rb") as stream:
            stream.seek(LBA * 512)
            if stream.read(512) != bytes(512) or disk.stat().st_size != SIZE:
                raise RuntimeError("SD control did not isolate overlay writes")
        return (root / "trace").read_bytes()


def controls(qemu):
    """Check setup traffic and exercise read, write and reread on a second overlay."""
    qemu = Path(qemu).resolve(strict=True)
    validate(_control(qemu, False), rejected=True)
    active = _control(qemu, True)
    blocks, windows = [], set()
    for event, detail in _events(active):
        if event == "block":
            blocks.append(detail)
        elif event == "card" and detail[0] == -1:
            windows.add((detail[1] & ~4095, detail[2]))
        else:
            raise RuntimeError("Unexpected activity in SD control")
    if (blocks != [(op, LBA * 512, 512) for op in (b"preadv", b"pwritev", b"preadv")]
            or windows != {(BASE, b"mtk-msdc"), (TOP, b"mtk-msdc.top")}):
        raise RuntimeError("SD control trace did not capture the expected I/O")
    return dict(cpu_stopped=True, snapshot_setup_writes=2, controller_windows=2,
                reads=2, writes=1, sector_bytes=512, readback_matched=True,
                base_sector_unchanged=True, hardware_ready=False)
