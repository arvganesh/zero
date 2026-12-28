"""Rehearse a complete PW7 user-area replay using only sparse synthetic files.

There are no command-line paths, device handles or permanent output files.
Matching an invented test image proves nothing about a physical restore.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

from qemu import storage_fixture
from stock.arm32 import layout, user_area
from stock.arm32.private_file import MAX_READ, open_checked

SIZE = 15_758_000_128
SECTOR = 512
# Offset each subsequent read by one sector relative to the normal 8 MiB
# grid. This forces reads across both region boundaries and 1 GiB splits.
STEP = MAX_READ - SECTOR
EMPTY = bytes(MAX_READ)


class _Mismatch(ValueError):
    """The replay's full-stream digest differs despite intact GPT copies."""


def _fixture():
    """Place unique markers in the sectors immediately around every seam."""
    if user_area.TOTAL != SIZE or layout.SECTOR != SECTOR:
        raise RuntimeError("Unexpected user-area geometry")
    marks = storage_fixture.make_metadata()
    # Obtain the seams independently of the verifier's Piece objects.
    seams = {p * SECTOR for start, end, _ in layout.CAPTURE for p in (start, end)}
    seams.update(range(1 << 30, SIZE, 1 << 30))
    for seam in seams:
        for offset in (seam - SECTOR, seam):
            # The right-hand sector of the last seam already holds the
            # secondary GPT table. Preserve both tables byte for byte.
            if offset >= storage_fixture.MIRROR:
                continue
            tag = struct.pack("<8sQ", b"ZEROtest", offset)
            marks[offset] = tag * (SECTOR // len(tag))
    return sorted(marks.items())


def _reference(marks, start, end):
    """Hash the conceptual byte range directly, independently of any I/O."""
    digest = hashlib.sha256()
    pos = start

    def zeros(count):
        while count:
            size = min(count, MAX_READ)
            digest.update(EMPTY[:size])
            count -= size

    for offset, data in marks:
        if offset >= end or offset + len(data) <= start:
            continue
        if offset < pos or offset + len(data) > end:
            raise RuntimeError("Overlapping or split synthetic marker")
        zeros(offset - pos)
        digest.update(data)
        pos = offset + len(data)
    zeros(end - pos)
    return digest.hexdigest()


def _check_sparse(root):
    # Fail before constructing a full-size fixture on a filesystem that
    # allocates all blocks on truncate.
    with (root / "probe").open("xb") as probe:
        probe.truncate(MAX_READ)
        if os.fstat(probe.fileno()).st_blocks * SECTOR >= MAX_READ:
            raise RuntimeError("Reassembly requires sparse temporary storage")


def _inputs(root, kind, marks):
    """Produce one set of private source pieces and independent receipts."""
    rows = []
    for item in user_area.FORMATS[kind]:
        with (root / item.name).open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.truncate(item.size)
            for offset, data in marks:
                if item.start <= offset < item.end:
                    stream.seek(offset - item.start)
                    stream.write(data)
        digest = _reference(marks, item.start, item.end)
        rows.append(f"{digest}  {item.name}\n")
    with (root / "SHA256SUMS").open("x", encoding="ascii") as catalog:
        os.fchmod(catalog.fileno(), 0o600)
        catalog.writelines(reversed(rows))
    return rows[0].split()[0] if kind == "whole" else None


def _pages(read, size):
    for offset in range(0, size, STEP):
        count = min(STEP, size - offset)
        data = read(offset, count)
        if type(data) is not bytes or len(data) != count:
            raise ValueError("Short synthetic replay read")
        yield offset, data


def _replay(source, sinks):
    """Read in image order, never in catalog order or lexical filename order."""
    with ExitStack() as stack:
        receipt = stack.enter_context(open_checked(source / "SHA256SUMS", max_size=4096))
        _, pieces, _ = user_area._catalog(receipt(0, receipt.size))
        files = [(p, stack.enter_context(open_checked(source / p.name, exact_size=p.size)))
                 for p in pieces]
        read = user_area._reader(files)
        outputs = [stack.enter_context((dst / "partial").open("xb")) for dst in sinks]
        for out in outputs:
            os.fchmod(out.fileno(), 0o600)
            out.truncate(SIZE)
        # A fresh, never reused file is essential. Skipping a zero run on an
        # existing image could leave bytes from an earlier generation behind.
        for offset, data in _pages(read, SIZE):
            if EMPTY.startswith(data):
                continue
            for pos in range(0, len(data), 4096):
                block = data[pos:pos + 4096]
                if not EMPTY.startswith(block):
                    for out in outputs:
                        out.seek(offset + pos)
                        if out.write(block) != len(block):
                            raise OSError("Short synthetic replay write")
        for out in outputs:
            out.flush()
            os.fsync(out.fileno())


def _accept(folder, expected):
    """Read back every byte before making the simulated result visible."""
    stage = folder / "partial"
    try:
        with open_checked(stage, exact_size=SIZE) as read:
            if not user_area._table(read)["known_fixture_id"]:
                raise RuntimeError("Expected a generated table")
            digest = hashlib.sha256()
            for _, data in _pages(read, SIZE):
                digest.update(data)
            if digest.hexdigest() != expected:
                raise _Mismatch("Reassembled bytes differ")
        # The target is always a new name in the same private trial directory.
        # link() fails if the name already exists.
        os.link(stage, folder / "accepted")
    finally:
        stage.unlink()


def _exercise(root, kind, expected):
    source = root / kind
    result = user_area.audit(source)
    if (result["integrity"] != "matched" or not result["complete"]
            or result["format"] != kind or result["verified_bytes"] != SIZE
            or result["partitions_verified"] != list(range(1, 11))
            or not result["table"]["known_fixture_id"] or result["hardware_ready"]
            or result["source_verified"] or result["payload_validity_verified"]):
        raise RuntimeError("Unexpected synthetic source verdict")
    sinks = [source]
    if kind == "split":
        fault = root / "interrupted"
        fault.mkdir(mode=0o700)
        sinks.append(fault)
    _replay(source, sinks)
    if kind == "split":
        # Corrupt the very last byte of p10 while preserving the secondary
        # table. A metadata-only read cannot detect this change.
        with (fault / "partial").open("r+b") as stream:
            stream.seek(storage_fixture.MIRROR - 1)
            original = stream.read(1)
            stream.seek(-1, os.SEEK_CUR)
            stream.write(bytes([original[0] ^ 1]))
        try:
            _accept(fault, expected)
        except _Mismatch:
            if any(fault.iterdir()):
                raise RuntimeError("Failed replay left an output")
        else:
            raise RuntimeError("Accepted corrupt synthetic replay")
    _accept(source, expected)
    if (source / "accepted").stat().st_size != SIZE or (source / "partial").exists():
        raise RuntimeError("Incomplete synthetic publication")
    return dict(pieces=len(user_area.FORMATS[kind]), validated_bytes=result["verified_bytes"],
                replayed_bytes=SIZE, whole_digest_matched=True)


def run():
    marks = _fixture()
    kinds = ("whole", "split", "regions")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _check_sparse(root)
        for kind in kinds:
            (root / kind).mkdir(mode=0o700)
        # Hash the independent reference streams in parallel. Audit and
        # replay serially to bound open descriptors and buffer requirements.
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(_inputs, root / kind, kind, marks) for kind in kinds]
            expected, _, _ = [job.result() for job in jobs]
        formats = {kind: _exercise(root, kind, expected) for kind in kinds}
    return dict(simulation="passed", hardware_ready=False, recovery="unverified",
                synthetic=True, image_bytes=SIZE, verified_backup_bytes=0, formats=formats,
                replayed_bytes=SIZE, whole_digest_matched=True,
                late_corruption_rejected=True, published_on_failure=False)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
