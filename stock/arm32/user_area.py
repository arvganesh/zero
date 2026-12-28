"""Check an explicitly selected local backup against the saved AO5 geometry.

No device access, restore, extraction or receipt creation. A matching SHA-256
receipt establishes agreement with the supplied digest, never its provenance.
"""
import argparse
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from qemu.book_image import MARKER
from qemu.storage_fixture import DISK as FIXTURE_DISK
from . import critical_content, gpt, kernel_profile, layout, private_file, user_superblock
from .private_file import MAX_READ, destination_stats, open_checked

TOTAL = layout.CAPACITY * layout.SECTOR
CHUNK = 1 << 30
HEAD = layout.CAPTURE[0][0] * layout.SECTOR
TAIL = layout.CAPTURE[-1][1] * layout.SECTOR
WHOLE = "mmcblk0.img"


@dataclass(frozen=True)
class Piece:
    start: int
    end: int
    name: str

    @property
    def size(self):
        return self.end - self.start


PARTS = tuple(Piece(a * layout.SECTOR, b * layout.SECTOR, f"mmcblk0p{i}.img")
              for i, (a, b, _) in enumerate(layout.CAPTURE, 1))
REGIONS = (Piece(0, HEAD, "mmcblk0.head.img"), *PARTS, Piece(TAIL, TOTAL, "mmcblk0.tail.img"))
SPLIT = tuple(Piece(pos, min(pos + CHUNK, TOTAL), f"{WHOLE}.{i:03d}")
              for i, pos in enumerate(range(0, TOTAL, CHUNK)))
FORMATS = {"whole": (Piece(0, TOTAL, WHOLE),), "split": SPLIT, "regions": REGIONS}


def plan(kind):
    """Only describe allowed receipt names. No host or device access."""
    return dict(format=kind, total_bytes=TOTAL, sector_bytes=layout.SECTOR,
                pieces=[dict(name=i.name, offset=i.start, bytes=i.size) for i in FORMATS[kind]])


def space(kind, directory):
    """Estimate the data blocks for one complete new bundle, without reserving space."""
    stats = destination_stats(directory)
    block = stats.f_frsize or stats.f_bsize
    if block <= 0 or stats.f_bavail < 0 or stats.f_bavail > stats.f_blocks:
        raise ValueError("Unavailable filesystem capacity")
    pieces = FORMATS[kind]
    # 64 digest characters, two spaces, a canonical ASCII name and LF per line.
    receipt = sum(67 + len(piece.name) for piece in pieces)
    sizes = [piece.size for piece in pieces] + [receipt]
    required = sum((size + block - 1) // block * block for size in sizes)
    available = stats.f_bavail * block
    readonly = bool(stats.f_flag & os.ST_RDONLY)
    return dict(available_bytes=available, allocation_unit_bytes=block,
                estimated_bytes=required, largest_file_bytes=max(sizes),
                shortfall_bytes=max(0, required - available), read_only=readonly,
                space_check_passed=available >= required and not readonly,
                verified_bytes=0, hardware_ready=False)


def _coverage(status="not supplied"):
    return dict(integrity=status, format=None, expected_bytes=TOTAL, verified_bytes=0,
                missing_bytes=TOTAL, complete=False, partitions_verified=[],
                missing_partitions=list(range(1, len(PARTS)+1)), gpt="not checked",
                source_verified=False, recovery="unverified", hardware_ready=False,
                critical_content=critical_content.Scan().report(), user_store="not checked",
                content_warnings=[], payload_validity_verified=False)


def _catalog(data):
    if not data or not data.endswith(b"\n"):
        raise ValueError("Missing or incomplete checksum catalog")
    receipts = {}
    for row in data[:-1].split(b"\n"):
        match = re.fullmatch(rb"([0-9a-f]{64})  ([a-z0-9.]+)", row)
        if not match:
            raise ValueError("Malformed checksum record")
        name = match[2].decode("ascii")
        if name in receipts:
            raise ValueError("Repeated checksum record")
        receipts[name] = match[1].decode("ascii")
    # Never treat a receipt field as a path. The only names opened below
    # come from the canonical geometry above, including split part numbers.
    for kind, plan in FORMATS.items():
        selected = [item for item in plan if item.name in receipts]
        if len(selected) == len(receipts):
            return kind, selected, receipts
    raise ValueError("Unknown or mixed backup layout")


def _open_pieces(stack, folder, kind, items):
    """Keep original catalog names and hashes for compressed split images."""
    if kind == "split":
        fd, edges = private_file._walk(stack, private_file._parts(folder))
        expected = {p.name + ".gz" for p in FORMATS[kind]}

        def listing():
            private_file._check_ancestry(edges)
            info = os.fstat(fd)
            private_file._private(info, (0o500, 0o700))
            return info.st_mtime_ns, info.st_ctime_ns, set(os.listdir(fd))

        initial = listing()
        compressed = bool(initial[2] & expected)

        def unchanged():
            if listing() != initial:
                raise ValueError("Split bundle changed during verification")

        stack.callback(unchanged)
        if compressed:
            from . import gzip_piece
            if tuple(items) != FORMATS[kind] or initial[2] != expected | {"SHA256SUMS"}:
                raise ValueError("Expected only the complete compressed split set")
            files = []
            for item in items:
                source = stack.enter_context(open_checked(folder / (item.name + ".gz"),
                                                          max_size=item.size + (1 << 20)))
                files.append((item, gzip_piece.reader(source, item.size)))
            return "split-gzip", files
    return kind, [(p, stack.enter_context(open_checked(folder / p.name, exact_size=p.size)))
                  for p in items]


def _digest(read, offset, scan):
    digest = hashlib.sha256()
    for pos in range(0, read.size, MAX_READ):
        chunk = read(pos, min(MAX_READ, read.size - pos))
        digest.update(chunk)
        scan.feed(offset + pos, chunk)
    return digest.hexdigest()


def _reader(files):
    starts = [piece.start for piece, _ in files]

    def read_at(offset, length):
        if (offset < 0 or length < 0 or length > MAX_READ or offset + length > TOTAL):
            raise ValueError("Read outside backup")
        data = bytearray()
        while length:
            i = bisect_right(starts, offset) - 1
            if i < 0 or offset >= files[i][0].end:
                raise ValueError("Missing backup extent")
            piece, read = files[i]
            size = min(length, piece.end - offset)
            data.extend(read(offset - piece.start, size))
            offset += size
            length -= size
        return bytes(data)
    return read_at


def _covered(items, region):
    return sum(max(0, min(i.end, region.end) - max(i.start, region.start))
               for i in items) == region.size


def _table(read):
    synthetic = False

    def checked(offset, size):
        nonlocal synthetic
        data = read(offset, size)
        if offset == 0 and data.startswith(MARKER):
            raise ValueError("Virtual card marker")
        if offset == layout.SECTOR:
            synthetic = data[56:72] == FIXTURE_DISK
        return data
    table = gpt.validate(checked)
    table["known_fixture_id"] = synthetic
    return table


def inspect_table(path):
    """Only the GPT and protective MBR. Never attribute payload coverage."""
    with open_checked(path, exact_size=TOTAL) as read:
        table = _table(read)
    return _screen(dict(_coverage("metadata only"), gpt="matched", table=table))


def inspect_kernel(path):
    """Check a private p1 image or a standalone copy of its FIT."""
    with open_checked(path, max_size=kernel_profile.SIZE) as read:
        result = kernel_profile.inspect(read, read.size)
    return _screen(dict(_coverage("metadata only"), kernel_profile=result))


def inspect_store(path):
    """Accept a detached primary header, raw p10 or a complete user-area image."""
    result = _coverage("metadata only")
    with open_checked(path, max_size=TOTAL) as read:
        if read.size == user_superblock.SIZE:
            result["format"] = "detached"
            store = user_superblock.inspect(lambda pos, size: read(0, size), primary_only=True)
        elif read.size == PARTS[-1].size:
            result["format"] = "p10"
            store = user_superblock.inspect(read)
        elif read.size == TOTAL:
            result["format"] = "whole"
            result["table"] = _table(read)
            result["gpt"] = "matched"
            store = user_superblock.inspect(lambda pos, size: read(PARTS[-1].start + pos, size))
        else:
            raise ValueError("Unsupported user-store input size")
        result["user_store"] = store
    return _screen(result)


def known_fixture(result):
    return result.get("table", {}).get("known_fixture_id", False) or result.get("single_header_fixture_id", False)


def _screen(result):
    # Do not turn byte coverage into a claim that a restore will boot.
    issues = result["content_warnings"]
    if known_fixture(result):
        issues.append("generated test disk identifier")
    for part, status in result["critical_content"].items():
        if status in ("all-00", "all-ff"):
            issues.append(f"{part} contains only {status[-2:]} bytes")
        elif result["complete"] and status != "other":
            issues.append(f"{part} content check incomplete")
    kernel = result.get("kernel_profile")
    if kernel is not None:
        if kernel["status"] != "matched":
            issues.append("kernel differs from archived AO5 format")
        elif kernel["embedded_storage_binding"] == "other":
            issues.append("unknown storage binding in kernel tree")
    store = result["user_store"]
    if isinstance(store, dict) and store["status"] not in ("matched", "primary only"):
        issues.append("user-store headers need review")
    return result


def _content(result, scan, numbers, read):
    result["critical_content"] = scan.report()
    # Only report the comparison once every supplied source receipt matches.
    result["archive_comparison"] = scan.reference.report()
    if 1 in numbers and result["critical_content"]["p1"] == "other":
        result["kernel_profile"] = kernel_profile.inspect(
            lambda pos, size: read(PARTS[0].start + pos, size), PARTS[0].size)
    if 10 in numbers:
        result["user_store"] = user_superblock.inspect(
            lambda pos, size: read(PARTS[-1].start + pos, size))


def _verify(folder):
    with ExitStack() as stack:
        receipt = stack.enter_context(open_checked(folder / "SHA256SUMS", max_size=4096))
        kind, items, digests = _catalog(receipt(0, receipt.size))
        kind, files = _open_pieces(stack, folder, kind, items)
        read = _reader(files)
        result = _coverage()
        result["format"] = kind
        if items[0].start == 0 and read(0, len(MARKER)) == MARKER:
            raise ValueError("Virtual card marker")
        if items[0].start == 0 and items[-1].end == TOTAL:
            try:
                result["table"] = _table(read)
            except ValueError:
                return dict(result, integrity="invalid", gpt="mismatch")
            result["gpt"] = "matched"
        elif items[0].start == 0 or items[-1].end == TOTAL:
            # A lone header cannot validate the GPT, but the fixture ID
            # still identifies simulated evidence in a partial backup.
            pos = layout.SECTOR if items[0].start == 0 else TOTAL - layout.SECTOR
            if read(pos + 56, 16) == FIXTURE_DISK:
                result["single_header_fixture_id"] = True
        scan = critical_content.Scan()
        for part, source in files:
            if _digest(source, part.start, scan) != digests[part.name]:
                return dict(result, integrity="checksum mismatch")
        numbers = [n for n, region in enumerate(PARTS, 1) if _covered(items, region)]
        verified = sum(item.size for item in items)
        complete = verified == TOTAL and result["gpt"] == "matched"
        _content(result, scan, numbers, read)
        result.update(integrity="matched" if complete else "partial", complete=complete,
                      verified_bytes=verified, missing_bytes=TOTAL-verified,
                      partitions_verified=numbers,
                      missing_partitions=[n for n in range(1, len(PARTS)+1) if n not in numbers])
        return _screen(result)


def audit(folder=None):
    """Inspect only the bundle requested by the caller. No path discovery."""
    if folder is None:
        return _coverage()
    try:
        return _verify(Path(folder))
    except (ValueError, OSError, RuntimeError, TypeError):
        return _coverage("invalid")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", choices=FORMATS, help="Print expected filenames and byte ranges without opening files")
    group.add_argument("--bundle", type=Path, help="Private local directory with images and SHA256SUMS")
    group.add_argument("--table-only", type=Path, help="Read only the partition tables of one raw image")
    group.add_argument("--kernel-metadata", type=Path,
                       help="Check a private Amaro kernel partition or standalone FIT")
    group.add_argument("--store-metadata", type=Path,
                       help="Inspect a local 1024-byte primary header, exact p10 or whole image")
    parser.add_argument("--check-space", type=Path,
                        help="With --plan, estimate space in an existing private local directory")
    args = parser.parse_args()
    if args.check_space is not None and not args.plan:
        parser.error("--check-space requires --plan")
    if args.plan:
        description = plan(args.plan)
        if args.check_space is not None:
            try:
                check = space(args.plan, args.check_space)
            except (OSError, ValueError):
                check = dict(space_check_passed=False, hardware_ready=False, verified_bytes=0,
                             error="Cannot check space. Select a private local directory with mode 0700.")
            description["space"] = check
            if not check["space_check_passed"]:
                print(json.dumps(description, indent=2))
                return 1
        print(json.dumps(description, indent=2))
        return 0
    if args.bundle is not None:
        report = audit(args.bundle)
        ok = report["complete"]
    else:
        try:
            if args.kernel_metadata is not None:
                report = inspect_kernel(args.kernel_metadata)
                ok = report["kernel_profile"]["status"] == "matched"
            elif args.store_metadata is not None:
                report = inspect_store(args.store_metadata)
                ok = report["user_store"]["status"] not in ("invalid", "unsupported")
            else:
                report = inspect_table(args.table_only)
                ok = True
        except (OSError, ValueError, RuntimeError):
            report = _coverage("invalid")
            ok = False
    print(json.dumps(report, indent=2))
    if not ok:
        return 1
    return 2 if report["content_warnings"] else 0


if __name__ == "__main__":
    sys.exit(main())
