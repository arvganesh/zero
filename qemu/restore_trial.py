"""Compare generated PW7 storage with a stale file sector and reversed boot areas.

No arguments, device access or existing backup inputs. Only fresh temporary
files are used. Requires sparse storage and e2fsprogs.
"""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import tempfile

from stock.arm32 import backup_audit, restore_check, user_area as area
from . import reassembly_trial, storage_fixture, user_fixture as fs

SECTOR = 512
STALE = b"old!" * 128
EXPECTED = b"A" * SECTOR + bytes(SECTOR) + b"Z" * (fs.BLOCK - 2 * SECTOR)
OLD = EXPECTED[:SECTOR] + STALE + EXPECTED[2 * SECTOR:]


def _project(source, target, offset, size, *, skip=None):
    """Copy a sparse range into a new temporary file, optionally missing one zero sector."""
    end = offset + size
    if (offset < 0 or size <= 0 or end > os.fstat(source).st_size
            or (skip is not None and (skip % SECTOR or not offset <= skip <= end - SECTOR
                                      or os.pread(source, SECTOR, skip) != bytes(SECTOR)))):
        raise ValueError("Unexpected simulated range")
    target.truncate(size)
    if skip is not None:
        target.seek(skip - offset)
        target.write(STALE)
    pos, copied = offset, 0
    while pos < end:
        try:
            start = os.lseek(source, pos, os.SEEK_DATA)
        except OSError as exc:
            if exc.errno != errno.ENXIO:
                raise
            break
        if start >= end:
            break
        stop = min(end, os.lseek(source, start, os.SEEK_HOLE))
        copied += stop - start
        if not pos <= start < stop or copied > 160 << 20:
            raise ValueError("Sparse temporary files required")
        runs = [(start, stop)] if skip is None else [(start, min(skip, stop)), (max(skip+SECTOR, start), stop)]
        for left, right in runs:
            while left < right:
                data = os.pread(source, min(right-left, 1 << 20), left)
                if not data:
                    raise ValueError("Short fixture read")
                target.seek(left-offset)
                target.write(data)
                left += len(data)
        pos = stop


def _make_disk(folder, volume):
    block, = fs._run(volume.parent, "debugfs", "-R", "blocks /edata/ZERO.BIN", volume.name).split()
    start = fs.FS_START + int(block) * fs.BLOCK
    if not fs.FS_START <= start <= fs.FS_START + (fs.BLOCKS-1) * fs.BLOCK:
        raise ValueError("Unexpected witness extent")
    disk = folder / area.WHOLE
    with disk.open("x+b") as stream, volume.open("rb") as source:
        os.fchmod(stream.fileno(), 0o600)
        stream.truncate(area.TOTAL)
        for offset, data in storage_fixture.make_metadata().items():
            stream.seek(offset)
            stream.write(data)
        for part in area.PARTS[:-1]:
            stream.seek(part.start)
            stream.write(part.start.to_bytes(8, "little") * 64)
        stream.seek(area.PARTS[-1].start)
        stream.write(fs.GUARD)
        fs._copy_sparse(source.fileno(), stream)
        stream.seek(start)
        if stream.read(fs.BLOCK) != EXPECTED:
            raise ValueError("Witness differs from generated data")
    fs._archive(disk)
    return disk, start + SECTOR


def _witness(disk, expected):
    """Extract the filesystem again from the resulting card before testing it."""
    fs._archive(disk)
    with tempfile.TemporaryDirectory(dir=disk.parent.parent) as tmp:
        folder = Path(tmp)
        with disk.open("rb") as source, (folder / "volume").open("xb") as out:
            _project(source.fileno(), out, fs.FS_START, fs.BLOCKS * fs.BLOCK)
        fs._run(folder, "e2fsck", "-fn", "volume")
        fs._run(folder, "debugfs", "-R", "dump /edata/ZERO.BIN witness", "volume")
        if (folder / "witness").read_bytes() != expected:
            raise ValueError("Unexpected witness after replay")


def _save(path, data):
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)


def _receipt(disk):
    with disk.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    _save(disk.parent / "SHA256SUMS", f"{digest}  {area.WHOLE}\n".encode())


def _boots(root, order):
    root.mkdir(mode=0o700)
    for n, value in enumerate(order):
        folder = root / f"boot{n}-backup"
        folder.mkdir(mode=0o700)
        name = f"boot{n}.img"
        data = bytes((value, 127)) * (backup_audit.SIZE // 2)
        _save(folder / name, data)
        receipt = f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
        if n == 0:
            _save(folder / "SHA256SUMS", receipt)
        else:
            for label in ("sha256.boot1.txt", "mac.boot1.sha256"):
                _save(folder / label, receipt)
            _save(folder / "status.boot1.txt",
                  f"PW7-Boot1-{value:06x}\n".encode() + b"8192+0 records in\n8192+0 records out\n"
                  b"4194304 bytes (4.0MB) copied, 1.0 seconds, 4.0MB/s\nComplete 4194304\n")


def _compare(before, after, first, second, expected, swapped):
    result = restore_check.check(before, first, after, second)
    if (result["different_regions"] != expected or result["boot_pair_reversed"] is not swapped
            or result["compared_bytes"] != area.TOTAL + 2 * backup_audit.SIZE
            or result["hardware_ready"] or result["recovery"] != "unverified"
            or not result["known_fixture_detected"] or not result["review_required"]
            or restore_check.exit_code(result) != (2 if expected else 3)):
        raise ValueError("Unexpected comparison result")
    return result


def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        reassembly_trial._check_sparse(root)
        before, after = root / "before", root / "after"
        for folder in (before, after):
            folder.mkdir(mode=0o700)
        original, reversed_pair, correct = root / "original", root / "reversed", root / "correct"
        _boots(original, (3, 4))
        _boots(reversed_pair, (4, 3))
        _boots(correct, (3, 4))
        volume = fs._format(root, EXPECTED, archive=True)
        disk, skip = _make_disk(before, volume)
        returned = after / area.WHOLE
        with disk.open("rb") as source, returned.open("x+b") as out:
            os.fchmod(out.fileno(), 0o600)
            _project(source.fileno(), out, 0, area.TOTAL, skip=skip)
            out.seek(skip)
            if out.read(SECTOR) != STALE:
                raise ValueError("Expected stale witness")
            _receipt(disk)
            _receipt(returned)
            _witness(returned, OLD)
            stale = _compare(before, after, original, correct, ["p10 userdata"], False)
            out.seek(skip)
            out.write(bytes(SECTOR))
            out.flush()
        (after / "SHA256SUMS").unlink()
        _receipt(returned)
        _witness(returned, EXPECTED)
        swapped = _compare(before, after, original, reversed_pair, ["boot0", "boot1"], True)
        matched = _compare(before, after, original, correct, [], False)
    return dict(simulation="passed", synthetic=True, stale_sector_bytes=SECTOR,
                stale_file_changed=True, corrected_file_matched=True, both_filesystem_checks_passed=True,
                stale=stale, swapped=swapped, corrected=matched, verified_backup_bytes=0,
                recovery="unverified", hardware_ready=False)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=2))
