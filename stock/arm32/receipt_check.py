"""Check private PW7 readback receipts against one retained full backup.

Only the retained image is read. Matching a second catalog cannot prove
that a readback happened, establish provenance or demonstrate recovery.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys

from . import compare_backup as backup, critical_content, private_file, user_area as area


def _snapshot(fd):
    info = os.fstat(fd)
    private_file._private(info, (0o500, 0o700))
    with os.scandir(fd) as entries:
        first = next(entries, None)
        if first is None or first.name != "SHA256SUMS" or next(entries, None) is not None:
            raise ValueError("Expected only a receipt catalog")
    entry = os.stat("SHA256SUMS", dir_fd=fd, follow_symlinks=False)
    return info.st_ctime_ns, info.st_mtime_ns, private_file._snapshot(entry)


def _unchanged(fd, initial):
    if _snapshot(fd) != initial:
        raise ValueError("Changed catalog")


def _label(kind, index):
    if kind == "regions":
        return backup.LABELS[index]
    if kind == "split":
        return f"part {index:03d}"
    return "whole"


def _check(before, receipts):
    with ExitStack() as stack:
        source = backup._directory(stack, before)
        folder, ancestry = private_file._walk(stack, private_file._parts(receipts))
        stack.callback(private_file._check_ancestry, ancestry)
        if os.path.samestat(source, os.fstat(folder)):
            raise ValueError("Select separate directories")
        stack.callback(_unchanged, folder, _snapshot(folder))
        read = stack.enter_context(private_file.open_checked(receipts / "SHA256SUMS", max_size=4096))
        kind, pieces, checks = area._catalog(read(0, read.size))
        if tuple(pieces) != area.FORMATS[kind]:
            raise ValueError("Incomplete readback catalog")

        retained, files, hashes, fixture = backup._bundle(stack, before)
        ends = sorted({p.end for p in pieces} | {p.end for p, _ in files})
        index = pos = 0
        digest = hashlib.sha256()
        differences = []
        scan = critical_content.Scan()
        # The stream checks each original receipt after yielding its last
        # block. Always exhaust it, including after the final readback piece.
        for data in backup._stream(files, hashes, ends):
            if index >= len(pieces) or not pieces[index].start <= pos < pos + len(data) <= pieces[index].end:
                raise ValueError("Inconsistent readback boundaries")
            scan.feed(pos, data)
            digest.update(data)
            pos += len(data)
            if pos == pieces[index].end:
                if digest.hexdigest() != checks[pieces[index].name]:
                    differences.append(_label(kind, index))
                index += 1
                digest = hashlib.sha256()
        if pos != area.TOTAL or index != len(pieces):
            raise ValueError("Incomplete evidence")
        warnings = backup._warnings(files, area.REGIONS, fixture, scan, False)
    return dict(content_warnings=warnings, review_required=bool(warnings or differences),
                comparison="different" if differences else "matched",
                before_format=retained, readback_format=kind, before_hashed_bytes=pos,
                different_pieces=differences, known_fixture_detected=fixture,
                before_gpt="matched", before_receipts="matched")


def check(before, receipts):
    """Return a redacted receipt comparison with no physical backup credit."""
    try:
        result = _check(Path(before), Path(receipts))
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        result = dict(comparison="unverified", review_required=True, content_warnings=None, before_hashed_bytes=0, different_pieces=None,
                      error="Check the private backup and separate complete readback catalog")
    return dict(result, scope="receipts only", compared_bytes=0, readback_verified_bytes=0,
                verified_backup_bytes=0, readback_gpt="not checked", origin="unverified",
                recovery="unverified", hardware_ready=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Avoid echoing private paths from unrecognized command-line arguments.
        self.exit(1, "Expected --before DIR --receipts DIR. See --help.\n")


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--before", type=Path, required=True, help="Private full backup directory")
    parser.add_argument("--receipts", type=Path, required=True,
                        help="Separate private directory containing only the readback SHA256SUMS")
    args = parser.parse_args()
    result = check(args.before, args.receipts)
    print(json.dumps(result, indent=2))
    return {"matched": 0, "different": 2, "unverified": 1}[result["comparison"]]


if __name__ == "__main__":
    sys.exit(main())
