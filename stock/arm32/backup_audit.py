"""Check existing private boot area files offline. Never export capture identifiers."""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
SIZE = 4 << 20
BUILD = ROOT / "target/boot-area-backup"
DIAGNOSTICS = ROOT.parent / "pw7-diagnostics"
ERRORS = (OSError, RuntimeError, ValueError, TypeError, OverflowError)

if not __package__:
    sys.path.insert(0, str(ROOT))
from stock.arm32 import private_file, user_area


class _LinkedImage(ValueError):
    """Keep the identity only to distinguish the working copy from a real copy."""

    def __init__(self, info):
        self.identity = info.st_dev, info.st_ino
        super().__init__("Linked boot image")


def _stamp(info, image):
    # Some original receipts are readable in the private parent. Working
    # images and receipts may also have owner execute permission.
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & (0o077 if image else 0o022)
            or not (info.st_size == SIZE if image else 0 < info.st_size <= 1024)):
        raise ValueError
    if info.st_nlink != 1:
        if image:
            raise _LinkedImage(info)
        raise ValueError
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_ctime_ns, info.st_mtime_ns)


def _file(stack, directory, name, image=False):
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    stamp = _stamp(info, image)
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    stack.callback(os.close, fd)

    def verify():
        with private_file._redact():
            if (_stamp(os.fstat(fd), image) != stamp
                    or _stamp(os.stat(name, dir_fd=directory, follow_symlinks=False), image) != stamp):
                raise ValueError

    verify()
    data = os.pread(fd, info.st_size + 1, 0)
    if len(data) != info.st_size:
        raise ValueError
    verify()
    stack.callback(verify)
    if image:
        return hashlib.sha256(data).hexdigest(), stamp[:2]
    return data.decode("ascii")


def _bundle(stack, folder, area, retained):
    name = area + ".img"
    catalog = retained and area == "boot0"
    suffix = ".boot1" if area == "boot1" else ""
    receipts = ["SHA256SUMS"] if catalog else ["sha256" + suffix + ".txt", "mac" + suffix + ".sha256"]
    status = "status" + suffix + ".txt"
    expected = [name, *receipts] + ([] if catalog else [status])
    parts = private_file._parts(folder)
    try:
        directory, edges = private_file._walk(stack, parts)
    except FileNotFoundError:
        # A cleaned working directory is optional. Invalidate that observation
        # if a new copy appears before the rest of the evidence was checked.
        def absent():
            with private_file._redact(), ExitStack() as check:
                try:
                    private_file._walk(check, parts)
                except FileNotFoundError:
                    return
                raise ValueError

        stack.callback(absent)
        return None

    def snapshot():
        private_file._check_ancestry(edges)
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError
        present = set()
        for entry in expected:
            try:
                os.stat(entry, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            present.add(entry)
        return present

    initial = snapshot()

    def verify():
        with private_file._redact():
            if snapshot() != initial:
                raise ValueError

    stack.callback(verify)
    if not initial:
        return None
    if initial != set(expected):
        raise ValueError
    digest, identity = _file(stack, directory, name, image=True)
    for receipt in receipts:
        if _file(stack, directory, receipt) != f"{digest}  {name}\n":
            raise ValueError
    if not catalog:
        tag = "Boot1" if suffix else "Backup"
        pattern = (rf"PW7-{tag}-[a-fA-F0-9]{{6}}\n8192\+0 records in\n8192\+0 records out\n"
                   r"4194304 bytes \(4\.0MB\) copied, [0-9.]+ seconds, [0-9.]+MB/s\n"
                   + (r"(?:CSD missing\n)?" if suffix else "") + r"Complete 4194304\n?")
        if not re.fullmatch(pattern, _file(stack, directory, status)):
            raise ValueError
    verify()
    return digest, identity


def retained_pair(stack, diagnostics):
    """Pin both private retained bundles for a local comparison until stack exit.

    Return (digest, (device, inode)) for boot0 then boot1. These values are
    private. Never include them in a report or consume results before exit.
    """
    with private_file._redact():
        rows = tuple(_bundle(stack, Path(diagnostics) / (area + "-backup"), area, True)
                     for area in ("boot0", "boot1"))
        if None in rows or rows[0][0] == rows[1][0] or rows[0][1] == rows[1][1]:
            raise ValueError
        return rows


@dataclass
class _Evidence:
    status: str = "invalid"
    digest: str | None = None
    identity: tuple | None = None


def _capture(stack, folder, area, retained):
    """Keep all four bundles pinned. Report any later change against its own row."""
    result = _Evidence()
    handles = ExitStack()

    def finish():
        try:
            handles.close()
        except ERRORS:
            result.status, result.digest, result.identity = "invalid", None, None

    stack.callback(finish)
    try:
        value = _bundle(handles, folder, area, retained)
        if value is None:
            result.status = "missing"
        else:
            result.digest, result.identity = value
            result.status = "verified"
    except _LinkedImage as exc:
        result.identity = exc.identity
    except ERRORS:
        pass
    return result


def audit(build=BUILD, diagnostics=DIAGNOSTICS, *, user_backup=None):
    """Report integrity only. A working copy can disappear during cargo clean."""
    areas = {}
    digests = set()
    with ExitStack() as stack:
        evidence = {
            area: (_capture(stack, build, area, False),
                   _capture(stack, diagnostics / (area + "-backup"), area, True))
            for area in ("boot0", "boot1")
        }
        user = user_area.audit(user_backup)
    for area, (working, retained) in evidence.items():
        agreement = "unavailable"
        if working.identity is not None and working.identity == retained.identity:
            agreement = "same file"
        elif working.digest and retained.digest:
            agreement = "matched" if working.digest == retained.digest else "conflict"
        if retained.digest:
            digests.add(retained.digest)
        areas[area] = dict(expected_bytes=SIZE, working_copy=working.status,
                           retained_copy=retained.status, agreement=agreement)
    ok = len(digests) == 2 and all(
        row["working_copy"] == "missing" or row["agreement"] == "matched"
        for row in areas.values())
    # Preserve all receipt and content evidence for inspection. A generated
    # GPT identifies a rehearsal even when every byte matches its receipt.
    fixture = user_area.known_fixture(user)
    return dict(areas=areas, integrity="passed" if ok else "incomplete or inconsistent",
                user_area=user, user_area_verified_bytes=0 if fixture else user["verified_bytes"],
                numbered_partitions_verified=[] if fixture else user["partitions_verified"],
                recovery="unverified", hardware_ready=False)


if __name__ == "__main__":
    report = audit()
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["integrity"] == "passed" else 1)
