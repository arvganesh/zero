"""Compare the simulator card with saved AO5 user-area geometry, offline."""
import os
from pathlib import Path
import re
import stat
import sys

from .report import ROOT, overlaps
from qemu import book_image


SECTOR = 512  # Linux sysfs start and size are measured in 512-byte sectors.
CAPACITY = 30_777_344
# Fixed reference for this capture only. Each row is (first, exclusive end, label).
# Do not infer content, permissions or available space from a partition name.
CAPTURE = (
    (2048, 28672, "kernel"),
    (28672, 45056, "wfm"),
    (45056, 47104, "reserved0"),
    (47104, 49152, "reserved1"),
    (49152, 1097728, "persist"),
    (1097728, 1130496, "miscdata"),
    (1130496, 3227648, "snapshot"),
    (3227648, 5849088, "system"),
    (5849088, 6897664, "cache"),
    (6897664, 30777311, "userdata"),
)
CSV = ROOT / "qemu/ao5-emmc.csv"
STOCK = ROOT / "target/stock-arm32/session/report.txt"
PARTITIONS = ROOT / "target/partition-check/report.txt"


def _read(path, limit, *, optional=False):
    """Read bounded local text only. Never propagate paths or file contents."""
    if path is None and optional:
        return None
    try:
        path = Path(path).absolute()
        # macOS exposes its temporary directories through two system aliases.
        if (sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",))
                and Path("/", path.parts[1]).is_symlink()):
            path = Path("/private", *path.parts[1:])
        if ".." in path.parts or path.parent.resolve() != path.parent:
            raise ValueError("Expected an evidence file without symlinks")
        try:
            info = path.lstat()
        except FileNotFoundError:
            if optional:
                return None
            raise
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Expected a bounded regular evidence file")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
                raise ValueError("Evidence file changed before opening")
            raw = stream.read(limit + 1)
        if len(raw) != info.st_size or any(b < 32 and b not in b"\r\n\t" for b in raw):
            raise ValueError("Incomplete or invalid evidence file")
        return raw.decode("ascii").splitlines()
    except (OSError, RuntimeError, UnicodeError, TypeError):
        raise ValueError("Cannot read local layout evidence") from None


def _csv(rows):
    # Canonical decimal fields also reject repeated headers, extra columns,
    # reordering and inconsistent redundant end/byte counts.
    expected = ["partition,first_sector,end_sector_exclusive,sector_count,bytes"]
    for n, (start, end, _) in enumerate(CAPTURE, 1):
        count = end - start
        expected.append(f"p{n},{start},{end},{count},{count * SECTOR}")
    if rows != expected:
        raise ValueError("Unexpected AO5 partition CSV or changed sector geometry")


def _framed(rows, start, end):
    if rows[0] != start or rows[-1] != end or rows.count(start) != 1 or rows.count(end) != 1:
        raise ValueError("Wrong or truncated layout report")


def _stock(rows):
    _framed(rows, "InkLab stock test 1", "END InkLab")
    # The shell glob lists p10 between p1 and p2. Preserve duplicates when
    # comparing so two identical readings cannot substitute for a missing one.
    actual = [s for s in rows if s.lstrip().startswith(("partition", "/sys/block/mmcblk0/"))]
    expected = [f"/sys/block/mmcblk0/size {CAPACITY}",
                f"/sys/block/mmcblk0/queue/logical_block_size {SECTOR}"]
    expected.extend(f"partition mmcblk0p{n} {a} {b - a}" for n, (a, b, _) in enumerate(CAPTURE, 1))
    if sorted(actual) != sorted(expected):
        raise ValueError("Stock report contradicts AO5 geometry or sector units")


def _partitions(rows):
    _framed(rows, "PW7 partition metadata v1", "END PW7 partition metadata")
    # Bind labels to the enclosing DEVICE section. Boot areas, RPMB and
    # virtual block devices are separate address spaces, never spare sectors.
    expected = {"mmcblk0": ["?", str(CAPACITY), "DEVNAME=mmcblk0"]}
    for n, (a, b, label) in enumerate(CAPTURE, 1):
        name = f"mmcblk0p{n}"
        expected[name] = [str(a), str(b - a), f"DEVNAME={name}", f"PARTN={n}", f"PARTNAME={label}"]
    actual = {}
    name = None
    for line in rows:
        if line.lstrip().startswith("DEVICE"):
            match = re.fullmatch(r"DEVICE (\S+) dev=\d+:\d+ ro=[01] start=(\?|\d+) sectors=(\d+)", line)
            if not match:
                raise ValueError("Malformed device section")
            name, start, count = match.groups()
            if name in actual or (name.startswith("mmcblk0p") and name not in expected):
                raise ValueError("Duplicate or unexpected physical partition")
            if name in expected:
                actual[name] = [start, count]
        elif line.lstrip().startswith(("PARTN", "DEVNAME")):
            if name in expected:
                actual[name].append(line)
            elif line.lstrip().startswith(("PARTN", "DEVNAME=mmcblk0p")):
                raise ValueError("Misplaced partition identity")
    if actual != expected:
        raise ValueError("Partition report contradicts AO5 geometry or labels")


def _gaps():
    # Include the leading and trailing areas even when no partition covers
    # them. They can contain disk metadata or other unverified data.
    first = 0
    for start, end, _ in (*CAPTURE, (CAPACITY, CAPACITY, "")):
        if first < start:
            yield dict(first_sector=first, end_sector_exclusive=start,
                       sector_count=start - first, bytes=(start - first) * SECTOR)
        first = end


def audit(csv_path=CSV, *, stock_report=STOCK, partition_report=PARTITIONS):
    """Report layout collisions. Missing private witnesses never authorize use."""
    _csv(_read(csv_path, 4096))
    witnesses = {}
    for key, path, check in (("stock_report", stock_report, _stock),
                             ("partition_report", partition_report, _partitions)):
        rows = _read(path, 64 * 1024, optional=True)
        if rows is not None:
            check(rows)
        witnesses[key] = "matched" if rows is not None else "missing"

    card = book_image
    if (card.SECTOR != SECTOR or card.START < 1 or card.VOLUME <= 0
            or card.BOOT < card.START + card.VOLUME or card.MAX_FIT <= 0
            or card.MAX_FIT % SECTOR or card.BOOT + card.MAX_FIT // SECTOR > card.SECTORS):
        raise ValueError("Unexpected simulated card geometry")
    parts = {n: (a, b - a) for n, (a, b, _) in enumerate(CAPTURE, 1)}
    labels = {n: name for n, (_, _, name) in enumerate(CAPTURE, 1)}
    # A whole-image copy spans every logical sector, including sparse holes.
    # The two partition intersections alone omit the MBR and later sectors.
    whole = {n: (min(b, card.SECTORS) - a) * SECTOR
             for n, (a, b, _) in enumerate(CAPTURE, 1) if a < card.SECTORS}
    physical, logical = CAPACITY * SECTOR, card.SECTORS * SECTOR
    return dict(physical_count=len(parts), simulated_count=2, compatible=False,
                witnesses=witnesses, sector_bytes=SECTOR, physical_sectors=CAPACITY,
                physical_bytes=physical, simulated_bytes=logical,
                overflow_bytes=max(0, logical - physical), labels=labels,
                unpartitioned=list(_gaps()), writable_space_verified=False,
                overlap_bytes=overlaps(parts),
                full_image=dict(overlap_bytes=whole, includes_partition_metadata=True,
                                spans_all_partitions=card.SECTORS >= CAPTURE[-1][1],
                                unpartitioned_bytes=min(physical, logical) - sum(whole.values()),
                                fits_capacity=logical <= physical))
