"""Keep an offline split AO5 backup in independently verifiable gzip files.

The source must include the complete original SHA256SUMS. The source payloads
can arrive one at a time. Nothing here reads a device or rewrites a source.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import zlib

from . import gzip_piece, private_file as private, user_area as area


CATALOG = "SHA256SUMS"
RESERVE = 64 << 20


def _write(out, data):
    if not data:
        return
    stats = os.fstatvfs(out.fileno())
    blocks = stats.f_frsize or stats.f_bsize
    if (blocks <= 0 or stats.f_flag & os.ST_RDONLY or
            stats.f_bavail * blocks < len(data) + RESERVE):
        raise OSError("Insufficient temporary space")
    if out.write(data) != len(data):
        raise OSError("Short local write")


@contextmanager
def _stage(folder, fd, name, verify):
    # Never replace an existing name, even if it appeared during a write.
    temp = ".packing-" + secrets.token_hex(12)
    raw = os.open(temp, os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    initial = os.fstat(raw)
    try:
        with os.fdopen(raw, "wb") as out:
            yield out
            out.flush()
            os.fsync(out.fileno())
            identity = private._snapshot(os.fstat(out.fileno()))
        verify(folder / temp)
        if identity != private._snapshot(os.stat(temp, dir_fd=fd, follow_symlinks=False)):
            raise ValueError("Staging file changed")
        os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        if os.path.samestat(initial, os.stat(temp, dir_fd=fd, follow_symlinks=False)):
            os.unlink(temp, dir_fd=fd)


def _check_catalog(path, expected):
    with private.open_checked(path, exact_size=len(expected)) as read:
        if read(0, read.size) != expected:
            raise ValueError("Different receipt set")


def _snapshot(fd, entries):
    info = os.fstat(fd)
    private._private(info, (0o700,))
    if set(os.listdir(fd)) != entries:
        raise ValueError("Unexpected concurrent change")
    files = {name: private._snapshot(os.stat(name, dir_fd=fd, follow_symlinks=False))
             for name in entries}
    return info.st_mtime_ns, info.st_ctime_ns, files


def _check_piece(path, piece, expected):
    with private.open_checked(path, max_size=piece.size + (1 << 20)) as source:
        read = gzip_piece.reader(source, piece.size)
        digest = hashlib.sha256()
        for pos in range(0, piece.size, private.MAX_READ):
            digest.update(read(pos, min(private.MAX_READ, piece.size - pos)))
        if digest.hexdigest() != expected:
            raise ValueError("Compressed readback disagreement")


def _compress(read, out, expected):
    codec = zlib.compressobj(1, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    digest = hashlib.sha256()
    for pos in range(0, read.size, private.MAX_READ):
        data = read(pos, min(private.MAX_READ, read.size - pos))
        digest.update(data)
        _write(out, codec.compress(data))
    if digest.hexdigest() != expected:
        raise ValueError("Source disagrees with receipt")
    _write(out, codec.flush())


def _pack(source, folder, index):
    with ExitStack() as stack:
        catalog = stack.enter_context(private.open_checked(source / CATALOG, max_size=4096))
        original = catalog(0, catalog.size)
        kind, pieces, hashes = area._catalog(original)
        if kind != "split" or tuple(pieces) != area.FORMATS["split"]:
            raise ValueError("Complete split catalog required")
        if index is not None and (type(index) is not int or not 0 <= index < len(pieces)):
            raise ValueError("Invalid split index")
        fd, edges = private._walk(stack, private._parts(folder))
        private._private(os.fstat(fd), (0o700,))
        stack.callback(private._check_ancestry, edges)
        files = {p.name + ".gz" for p in pieces}
        entries = set(os.listdir(fd))
        if entries:
            if CATALOG not in entries or entries - files - {CATALOG}:
                raise ValueError("Unrelated files in destination")
            _check_catalog(folder / CATALOG, original)
        else:
            with _stage(folder, fd, CATALOG, lambda path: _check_catalog(path, original)) as out:
                _write(out, original)
            entries.add(CATALOG)
        selected = pieces if index is None else [pieces[index]]
        new = 0
        for piece in selected:
            name = piece.name + ".gz"
            expected = hashes[piece.name]
            private._check_ancestry(edges)
            private._private(os.fstat(fd), (0o700,))
            if name in entries:
                _check_piece(folder / name, piece, expected)
                continue
            # Close and validate the input before publishing the new name.
            def verify(path):
                _check_piece(path, piece, expected)
                private._check_ancestry(edges)

            with _stage(folder, fd, name, verify) as out:
                with private.open_checked(source / piece.name, exact_size=piece.size) as read:
                    _compress(read, out, expected)
            new += 1
            entries.add(name)
        # The full audit closes its own descriptors before the final receipt
        # check. Keep the entire published set stable across both checks.
        published = _snapshot(fd, entries)

        def unchanged():
            if _snapshot(fd, entries) != published:
                raise ValueError("Packed files changed during verification")

        stack.callback(unchanged)
        _check_catalog(folder / CATALOG, original)
        result = dict(new_pieces=new, checked_this_call=len(selected), pieces_present=len(entries) - 1,
                      pieces_expected=len(pieces), complete=False, verified_bytes=0, status="partial")
        if entries == files | {CATALOG}:
            report = area.audit(folder)
            if not report["complete"] or report["format"] != "split-gzip":
                raise ValueError("Complete archive validation failed")
            _check_catalog(folder / CATALOG, original)
            result.update(complete=True, verified_bytes=report["verified_bytes"],
                          status="review" if report["content_warnings"] else "matched",
                          content_warnings=report["content_warnings"])
        return result


def pack(source, folder, index=None):
    try:
        result = _pack(Path(source), Path(folder), index)
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError, zlib.error):
        result = dict(status="unverified", verified_bytes=0, complete=False,
                      error="Check private directories, storage, source receipts and existing parts")
    return dict(result, source_verified=False, recovery="unverified", hardware_ready=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, "Expected --source DIR --into DIR [--piece INDEX]. See --help.\n")


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path, help="Private source with original split receipts")
    parser.add_argument("--into", required=True, type=Path, help="Separate 0700 local destination")
    parser.add_argument("--piece", type=int, choices=range(len(area.SPLIT)), help="Just one zero-based part")
    args = parser.parse_args()
    report = pack(args.source, args.into, args.piece)
    print(json.dumps(report, indent=2))
    return {"matched": 0, "partial": 3, "review": 2, "unverified": 1}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
