"""Compare two private PW7 user-area bundles locally and read-only.

Default to the entire user area. Opt in to comparing just the disk head,
kernel, waveform and disk tail by supplying --compact for both bundles.
No device access or restore. Equality covers the supplied bytes only. It
cannot establish origin, capture independence, consistency or bootability.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys

from . import critical_content, layout, private_file, user_area as area


LABELS = ("head", *(f"p{n} {part[2]}" for n, part in enumerate(layout.CAPTURE, 1)), "tail")
COMPACT = (area.REGIONS[0], area.REGIONS[1], area.REGIONS[2], area.REGIONS[-1])
COMPACT_SIZES = {piece.name: piece.size for piece in COMPACT}
COMPACT_SIZES["SHA256SUMS"] = sum(len(name) + 67 for name in COMPACT_SIZES)


def _compact_snapshot(fd):
    """Require exactly one private five-file export, including canonical case."""
    info = os.fstat(fd)
    private_file._private(info, (0o500, 0o700))
    remaining = set(COMPACT_SIZES)
    with os.scandir(fd) as entries:
        for entry in entries:
            if entry.name not in remaining:
                raise ValueError("Unexpected batch entry")
            remaining.remove(entry.name)
    if remaining:
        raise ValueError("Incomplete batch")
    files = {}
    for name, size in COMPACT_SIZES.items():
        item = os.stat(name, dir_fd=fd, follow_symlinks=False)
        files[name] = private_file._snapshot(item)
        if item.st_size != size:
            raise ValueError("Wrong file size")
    return info.st_mtime_ns, info.st_ctime_ns, files


def _check_compact(fd, before):
    if before != _compact_snapshot(fd):
        raise ValueError("Batch changed")


def _directory(stack, path, *, compact=False):
    # Compare actual directories, including on case-insensitive filesystems.
    # Walk without following links, and keep every edge pinned until exit.
    fd, edges = private_file._walk(stack, private_file._parts(path))
    stack.callback(private_file._check_ancestry, edges)
    info = os.fstat(fd)
    private_file._private(info, (0o500, 0o700))
    if compact:
        stack.callback(_check_compact, fd, _compact_snapshot(fd))
    return info


def _bundle(stack, folder, *, compact=False):
    receipt = stack.enter_context(private_file.open_checked(folder / "SHA256SUMS", max_size=4096))
    kind, pieces, digests = area._catalog(receipt(0, receipt.size))
    if compact and (kind != "regions" or tuple(pieces) != COMPACT):
        raise ValueError("Expected only head, p1, p2 and tail")
    if not compact and tuple(pieces) != area.FORMATS[kind]:
        raise ValueError("Incomplete backup")
    kind, files = area._open_pieces(stack, folder, kind, pieces)
    table = area._table(area._reader(files))
    return kind, files, digests, table["known_fixture_id"]


def _stream(files, digests, ends, compact=False):
    """Yield the same logical chunks for all layouts. Hash the bytes compared."""
    pos = 0
    for piece, source in files:
        # Only an explicitly requested compact catalog permits this gap.
        if compact and pos == COMPACT[2].end and piece == COMPACT[3]:
            pos = piece.start
        if pos != piece.start:
            raise ValueError("Missing or overlapping pieces")
        digest = hashlib.sha256()
        for end in ends:
            if end <= pos or end > piece.end:
                continue
            while pos < end:
                length = min(area.MAX_READ, end - pos)
                block = source(pos - piece.start, length)
                if len(block) != length:
                    raise ValueError("Incomplete read")
                digest.update(block)
                pos += length
                yield block
        if pos != piece.end or digest.hexdigest() != digests[piece.name]:
            raise ValueError("Invalid receipt")
    if pos != area.TOTAL:
        raise ValueError("Incomplete image")


def _warnings(files, regions, fixture, scan, compact):
    result = dict(area._coverage(), complete=not compact, table=dict(known_fixture_id=fixture))
    numbers = [n for n, part in enumerate(area.PARTS, 1) if area._covered(regions, part)]
    area._content(result, scan, numbers, area._reader(files))
    return area._screen(result)["content_warnings"]


def _compare(before, readback, *, compact=False):
    with ExitStack() as stack:
        first_dir = _directory(stack, before, compact=compact)
        second_dir = _directory(stack, readback, compact=compact)
        if os.path.samestat(first_dir, second_dir):
            raise ValueError("Select separate bundles")
        first, left, hashes, fixture = _bundle(stack, before, compact=compact)
        second, right, checks, other_fixture = _bundle(stack, readback, compact=compact)
        regions = COMPACT if compact else area.REGIONS
        labels = dict(zip(area.REGIONS, LABELS, strict=True))
        # Cut at every partition boundary as well as both sets of file
        # boundaries. No differing chunk can straddle two named regions.
        ends = sorted({p.end for p in regions} | {p.end for p, _ in left + right})
        pos = index = compared = 0
        changes = []
        original, returned = critical_content.Scan(), critical_content.Scan()
        # Exhaust both generators even after differences. A stale receipt
        # anywhere invalidates all tentative findings, including earlier ones.
        for a, b in zip(_stream(left, hashes, ends, compact),
                        _stream(right, checks, ends, compact), strict=True):
            region = regions[index]
            if len(a) != len(b) or not region.start <= pos < pos + len(a) <= region.end:
                raise ValueError("Inconsistent region boundaries")
            if a != b and labels[region] not in changes:
                changes.append(labels[region])
            original.feed(pos, a)
            returned.feed(pos, b)
            pos += len(a)
            compared += len(a)
            if pos == region.end:
                index += 1
                if index < len(regions):
                    pos = regions[index].start
        if (pos != area.TOTAL or index != len(regions)
                or compared != sum(region.size for region in regions)):
            raise ValueError("Incomplete comparison")
        return dict(comparison="different" if changes else "matched",
                    before_format=first, readback_format=second, compared_bytes=compared,
                    different_regions=changes, gpt="both checked", receipts="both matched",
                    known_fixture_detected=fixture or other_fixture,
                    content_warnings=dict(before=_warnings(left, regions, fixture, original, compact),
                                          readback=_warnings(right, regions, other_fixture, returned, compact)))


def compare(before, readback):
    try:
        result = _compare(Path(before), Path(readback))
    except (OSError, ValueError, TypeError, OverflowError, RuntimeError):
        result = dict(comparison="unverified", compared_bytes=0, different_regions=None,
                      error="Expected two distinct private complete bundles with valid GPTs and receipts")
    return dict(result, origin="unverified", recovery="unverified", hardware_ready=False)


def compare_compact(before, readback):
    """Require two exact head/p1/p2/tail catalogs. Never credit the intervening gap."""
    try:
        result = _compare(Path(before), Path(readback), compact=True)
    except (OSError, ValueError, TypeError, OverflowError, RuntimeError):
        result = dict(comparison="unverified", compared_bytes=0, different_regions=None,
                      error="Expected separate private head, p1, p2 and tail bundles with valid GPTs and receipts")
    return dict(result, scope="head-p1-p2-tail", complete_user_area=False,
                origin="unverified", recovery="unverified", hardware_ready=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--compact", action="store_true",
                        help="Require only the head, p1, p2 and tail in each receipt catalog")
    parser.add_argument("--before", required=True, type=Path, help="Original private bundle directory")
    parser.add_argument("--readback", required=True, type=Path, help="Separate private readback directory")
    args = parser.parse_args()
    result = (compare_compact if args.compact else compare)(args.before, args.readback)
    print(json.dumps(result, indent=2))
    return {"matched": 0, "unverified": 1, "different": 2}[result["comparison"]]


if __name__ == "__main__":
    sys.exit(main())
