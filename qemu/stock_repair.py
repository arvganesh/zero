"""Recover a synthetic Bellatrix4 system from an empty kernel partition.

All disk files are created here. No caller-supplied image, block device,
mount, device interface or command input to the guest is supported.
"""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from . import stock_geometry as stock
from .stock_return import _identity
from stock.arm32 import kernel_profile

P1, SIZE = stock.P1, stock.SIZE
ERROR = b"invalid fdt header"


def _copy_span(source, output, first, limit):
    """Copy only allocated spans to identical offsets in an empty sparse file."""
    cursor = first
    copied = 0
    while cursor < limit:
        try:
            start = os.lseek(source, cursor, os.SEEK_DATA)
        except OSError as error:
            if error.errno == errno.ENXIO:
                break
            raise
        if start >= limit:
            break
        end = min(limit, os.lseek(source, start, os.SEEK_HOLE))
        copied += end - start
        if start < cursor or end <= start or copied > 1536 << 20:
            raise ValueError("Unexpected virtual disk allocation")
        output.seek(start)
        while start < end:
            part = os.pread(source, min(4 << 20, end - start), start)
            if not part or output.write(part) != len(part):
                raise OSError("Short synthetic disk transfer")
            start += len(part)
        cursor = end


def _new_disk(folder, source, kernel):
    # The only output is a new file in the current test's private directory.
    # Both the loss and the repair leave the source disk read-only.
    if kernel is not None and len(kernel) != P1.size:
        raise ValueError("Expected a complete simulated p1")
    _identity(source)
    for name in ("bl2.img", "u-boot.bin", "tee.img"):
        with (folder / name).open("xb") as out:
            stock._copy(name, out)
    dest = folder / "synthetic.raw"
    with source.open("rb") as src, dest.open("xb") as out:
        out.truncate(SIZE)
        _copy_span(src.fileno(), out, 0, P1.start)
        if kernel is not None:
            out.seek(P1.start)
            if out.write(kernel) != P1.size:
                raise OSError("Incomplete synthetic kernel copy")
        _copy_span(src.fileno(), out, P1.end, SIZE)
        out.flush()
        os.fsync(out.fileno())
    dest.chmod(0o400)
    _identity(dest)
    return dest


def _kernel(disk):
    with disk.open("rb") as stream:
        stock.gpt.validate(lambda pos, size: os.pread(stream.fileno(), size, pos))
        stream.seek(P1.start)
        data = stream.read(P1.size)
    if len(data) != P1.size:
        raise OSError("Incomplete simulated p1")
    return data


def _inspect(data):
    return kernel_profile.inspect(lambda p, n: data[p:p+n], len(data))


def _validate_backup(data, expected):
    if len(data) != P1.size or hashlib.sha256(data).digest() != expected:
        raise ValueError("Virtual p1 readback mismatch")
    n, digest = stock.INPUTS["boot.img"]
    result = _inspect(data)
    if (result["status"] != "matched" or result["fit_bytes"] != n
            or hashlib.sha256(data[:n]).hexdigest() != digest or any(data[n:])):
        raise ValueError("Unexpected virtual kernel bytes")


def _failure(uart, trace):
    # A silent hang or a wrong disk cannot stand in for a rejected boot.
    lines = [row.strip() for row in uart.splitlines()]
    if (sum(line.startswith(b"U-Boot 2019.04-") for line in lines) != 1
            or lines.count(ERROR) != 1 or uart.index(b"U-Boot 2019.04-") > uart.index(ERROR)
            or any(marker in uart for marker in (b"Starting kernel", b"Linux version", stock.MOUNT, stock.LOOP))
            or b"R15=" in trace):
        raise RuntimeError("Missing explicit stock failure before Linux entry")
    rows = list(stock.IO.finditer(trace))
    if (len(rows) < 3 or len(rows) != trace.count(b"blk_co_p") or not trace.endswith(b"\n")
            or rows[0].group(2, 3) != rows[1].group(2, 3)
            or [(m[1], int(m[4]), int(m[5])) for m in rows[:2]] !=
            [(b"pwritev", 0, 65536), (b"pwritev", 65536, 131072)]):
        raise RuntimeError("Invalid overlay initialization during kernel loss trial")
    reads = 0
    for m in rows[2:]:
        offset, size = int(m[4]), int(m[5])
        if (m[1] != b"preadv" or m.group(2, 3) != rows[2].group(2, 3) or offset % 512
                or not size or size % 512 or offset + size > SIZE):
            raise RuntimeError("Unexpected storage traffic during kernel loss trial")
        if offset < P1.end and offset + size > P1.start:
            if (offset, size) != (P1.start, 512):
                raise RuntimeError("Unexpected kernel read after simulated loss")
            reads += 1
    if not reads:
        raise RuntimeError("Stock did not attempt to read the empty kernel header")
    return dict(header_rejected=True, kernel_sector_reads=reads, guest_writes=0,
                linux_entry_observed=False, user_mount_observed=False)


def _missing(qemu, folder, disk):
    uart, trace = folder / "uart", folder / "trace"
    with subprocess.Popen(stock._command(qemu, folder, disk), cwd=folder,
                          env=dict(os.environ, TMPDIR=str(folder)), stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as vm:
        try:
            deadline = time.monotonic() + 25
            rejected = None
            while vm.poll() is None and time.monotonic() < deadline:
                if ((uart.exists() and uart.stat().st_size > 1 << 20)
                        or (trace.exists() and trace.stat().st_size > 4 << 20)):
                    raise RuntimeError("Oversized missing-kernel evidence")
                if rejected is None and uart.exists() and ERROR in uart.read_bytes():
                    rejected = time.monotonic()
                if rejected is not None and time.monotonic() - rejected >= 2:
                    break
                time.sleep(.05)
        finally:
            if vm.poll() is None:
                vm.terminate()
            try:
                vm.wait(timeout=5)
            except subprocess.TimeoutExpired:
                vm.kill()
                vm.wait()
                raise RuntimeError("Could not stop virtual system") from None
    if vm.returncode:
        raise RuntimeError("Virtual machine exited unexpectedly")
    return _failure(uart.read_bytes(), trace.read_bytes())


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    stock.layout.audit(stock_report=None, partition_report=None)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        if shutil.disk_usage(root).free < 4 << 30:
            raise OSError("Kernel loss trial requires 4 GiB of free temporary storage")
        damaged = root / "blank"
        damaged.mkdir()
        # Retain only the simulated partition and its receipts for recovery.
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            original = stock._base(Path(tmp), True)
            whole = stock._digest(original)
            data = _kernel(original)
            receipt = hashlib.sha256(data).digest()
            _validate_backup(data, receipt)
            with (root / "p1").open("xb") as saved:
                os.fchmod(saved.fileno(), 0o600)
                if saved.write(data) != P1.size:
                    raise OSError("Incomplete simulated backup")
                saved.flush()
                os.fsync(saved.fileno())
            del data
            blank = _new_disk(damaged, original, None)
        if _kernel(blank) != bytes(P1.size):
            raise RuntimeError("Loss fixture still contains kernel bytes")
        initial = _identity(blank)
        failed = _missing(qemu, damaged, blank)
        if _identity(blank) != initial:
            raise RuntimeError("Failure observation changed the simulated disk")
        backup = (root / "p1").read_bytes()
        _validate_backup(backup, receipt)
        # Last byte of the 13 MiB partition is outside the shorter boot image.
        # Checking the boot image by itself would miss this corruption.
        damaged_tail = backup[:-1] + b"\x01"
        if _inspect(damaged_tail)["status"] != "matched":
            raise RuntimeError("Tail test inadvertently changed the boot image")
        try:
            _validate_backup(damaged_tail, receipt)
        except ValueError:
            pass
        else:
            raise RuntimeError("Failed to reject simulated backup tail damage")
        destination = root / "repaired"
        destination.mkdir()
        restored = _new_disk(destination, blank, backup)
        if _kernel(restored) != backup or stock._digest(restored) != whole:
            raise RuntimeError("Whole-disk readback failed before stock start")
        observed = stock._start_stock(qemu, destination, restored, True, whole)
    return dict(simulation="passed", synthetic=True, hardware_ready=False,
                recovery="unverified", temporary_boot="unverified", verified_backup_bytes=0,
                host_rebuilt=True, firmware="5.20.3", user_area_bytes=SIZE,
                saved_p1_bytes=P1.size, fit_bytes=stock.INPUTS["boot.img"][0],
                original_removed_before_test=True, damaged_tail_rejected=True,
                whole_readback_matched_before_boot=True, failure=failed, restored=observed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
