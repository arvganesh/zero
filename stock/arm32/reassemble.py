"""Rebuild a complete AO5 user area as a new private local file.

Use separate private directories. The only output is user-area.rebuilt.img.
No device access, replacement, capture receipts or boot-area handling.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys

from . import compare_backup as backup, critical_content, pack_split, private_file as private
from . import user_area as area

NAME = "user-area.rebuilt.img"
ZERO = bytes(private.MAX_READ)


def _check_dir(fd, edges, names, verify_only):
    private._check_ancestry(edges)
    private._private(os.fstat(fd), (0o500, 0o700) if verify_only else (0o700,))
    with os.scandir(fd) as entries:
        for entry in entries:
            names.remove(entry.name)
    if names:
        raise ValueError("Missing output")


def _verify(path, pieces, hashes, fixture):
    # Read back from disk by original logical offsets, independent of the
    # writer, gzip member boundaries and any sparse holes.
    with private.open_checked(path, exact_size=area.TOTAL) as read:
        if area._table(read)["known_fixture_id"] != fixture:
            raise ValueError("Unexpected disk identity")
        for p in pieces:
            digest = hashlib.sha256()
            for pos in range(p.start, p.end, area.MAX_READ):
                digest.update(read(pos, min(area.MAX_READ, p.end - pos)))
            if digest.hexdigest() != hashes[p.name]:
                raise ValueError("Rebuilt piece differs")


def _copy(files, hashes, fixture, out):
    scan = critical_content.Scan()
    pos = 0
    for block in backup._stream(files, hashes, [p.end for p, _ in files]):
        scan.feed(pos, block)
        pos += len(block)
        if out is not None:
            if ZERO.startswith(block):
                out.seek(pos)
            else:
                pack_split._write(out, block)
    if pos != area.TOTAL:
        raise ValueError("Short image")
    if out is not None:
        out.truncate(pos)
        os.fchmod(out.fileno(), 0o400)
    return backup._warnings(files, area.REGIONS, fixture, scan, False)


def _run(source, into, verify_only):
    with ExitStack() as stack, ExitStack() as inputs:
        origin = backup._directory(inputs, source)
        fd, edges = private._walk(stack, private._parts(into))
        if any(os.path.samestat(origin, entry) for _, _, entry in edges):
            raise ValueError("Output inside backup")
        _check_dir(fd, edges, {NAME} if verify_only else set(), verify_only)
        kind, files, hashes, fixture = backup._bundle(inputs, source)
        pieces = [p for p, _ in files]

        def snapshot(name):
            return private._snapshot(os.stat(name, dir_fd=fd, follow_symlinks=False))

        def verify(path):
            initial = snapshot(path.name)
            _verify(path, pieces, hashes, fixture)
            # Check every input through the end of readback, before publication.
            inputs.close()
            _check_dir(fd, edges, {path.name}, verify_only)
            if snapshot(path.name) != initial:
                raise ValueError("Output changed")

        if verify_only:
            expected = snapshot(NAME)
            warnings = _copy(files, hashes, fixture, None)
            verify(into / NAME)
        else:
            with pack_split._stage(into, fd, NAME, verify) as out:
                warnings = _copy(files, hashes, fixture, out)
                out.flush()
                written = os.fstat(out.fileno())
            final = os.stat(NAME, dir_fd=fd, follow_symlinks=False)
            expected = private._snapshot(final)
            # Linking changes ctime. Size, mtime, inode and mode must survive.
            if (not os.path.samestat(written, final) or final.st_size != area.TOTAL
                    or written.st_mtime_ns != final.st_mtime_ns or written.st_mode != final.st_mode):
                raise ValueError("Output changed")
        _check_dir(fd, edges, {NAME}, verify_only)
        if snapshot(NAME) != expected:
            raise ValueError("Output changed")
        return dict(status="review" if warnings else "matched", source_format=kind,
                    verified_bytes=area.TOTAL, pieces_rechecked=len(pieces),
                    content_warnings=warnings, known_fixture_detected=fixture,
                    gpt="source and rebuilt image checked")


def rebuild(source, into, *, verify_only=False):
    try:
        if type(verify_only) is not bool:
            raise ValueError
        result = _run(Path(source), Path(into), verify_only)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError):
        result = dict(status="unverified", verified_bytes=0, pieces_rechecked=0,
                      error="Check the complete private source, destination and free space")
    return dict(result, derived=True, verify_only=verify_only is True,
                verified_backup_bytes=0, independent_readback_verified=False,
                origin="unverified", recovery="unverified", hardware_ready=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, "Expected --source DIR --into DIR [--verify-only]. See --help.\n")


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True, help="Complete private backup")
    parser.add_argument("--into", type=Path, required=True, help="Empty owner-only local directory")
    parser.add_argument("--verify-only", action="store_true", help="Check an existing rebuild without writing")
    result = rebuild(**vars(parser.parse_args()))
    print(json.dumps(result, indent=2))
    return {"matched": 0, "review": 2, "unverified": 1}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
