"""Interrupt real ARM32 save requests on disposable Mac files without filling a disk."""
from contextlib import contextmanager, redirect_stderr
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from . import commit_trial as commit, journal


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _pair(reader):
    return [slot.read_bytes() if slot.exists() else None for slot in reader.slots]


def _short(count):
    write = os.pwrite
    return patch.object(os, "pwrite", side_effect=lambda fd, data, offset: write(fd, data[:count], offset))


def _reject(reader, line, fault, *, full, calls=1):
    error = io.StringIO()
    with fault as attempt, redirect_stderr(error):
        if not reader.state.consume(line) or not reader.state.failed:
            raise RuntimeError("Expected a rejected save")
    if attempt.call_count != calls or reader.state.storage_full != full:
        raise RuntimeError("Wrong storage failure or injection count")
    if full and error.getvalue().strip() != journal.FULL_WARNING:
        raise RuntimeError("Expected redacted storage warning")
    reader.console.expect(b"JOURNAL unconfirmed book=1 reason=storage\n")


@contextmanager
def _quota_on_create(missing):
    # Scope the quota to one absent journal slot. QEMU still needs scratch space.
    real_open = os.open
    attempted = []

    def limited(name, flags, *args, **kwargs):
        if name == missing and flags & os.O_CREAT:
            attempted.append(name)
            raise OSError(errno.EDQUOT, "Injected journal quota")
        return real_open(name, flags, *args, **kwargs)

    error = io.StringIO()
    with patch.object(os, "open", limited), redirect_stderr(error):
        yield
    if attempted != [missing] or error.getvalue().strip() != journal.FULL_WARNING:
        raise RuntimeError("Missing quota warning or repeated allocation")


def _first(reader, *, retry):
    # Two different first saves. A 54-byte second prefix must not inherit
    # the first bookmark, which starts at offset 54.
    old = _pair(reader)
    n = 54 if retry else 64
    line, block = reader.console.checkpoint(b"r" if retry else b"b", 1, 1,
                                            int(not retry), opened=retry)
    _reject(reader, line, _short(n), full=False)
    reader.console.screen(1, int(not retry), name="Read" if retry else "Home")
    if _pair(reader) != [block[:n].ljust(512, b"\0"), journal.BLANK]:
        raise RuntimeError("Short initial save retained stale data")
    if retry and (not any(old[0][54:60]) or journal._shape(block[:n] + old[0][n:])):
        raise RuntimeError("Fixture would not distinguish the stale bookmark")
    return n


def _turn(reader, stage):
    before = _pair(reader)
    line, block = reader.console.checkpoint(b"n", 4, 3, 1)
    shown = reader.frame()
    error = OSError(errno.ENOSPC, "Injected full storage")
    if stage == "quota":
        with patch.object(os, "pwrite", side_effect=AssertionError("Write after quota failure")):
            if not reader.state.storage_full or not reader.state.consume(line) or not reader.state.failed:
                raise RuntimeError("Full profile did not stay read-only")
        reader.console.expect(b"JOURNAL unconfirmed book=1 reason=storage\n")
        expected = before
    elif stage == "write":
        _reject(reader, line, patch.object(os, "pwrite", side_effect=error), full=True)
        expected = before
    elif stage == "prefix":
        _reject(reader, line, _short(64), full=False)
        expected = [before[0], block[:64] + before[1][64:]]
    elif stage == "sync":
        # Fail only the new record's sync, after confirming the previous one.
        sync, order = os.fsync, []

        def sync_slot(fd):
            if os.path.samestat(os.fstat(fd), reader.slots[1].stat()):
                order.append(1)
                raise error
            if not os.path.samestat(os.fstat(fd), reader.slots[0].stat()):
                raise RuntimeError("Unexpected sync target")
            order.append(0)
            sync(fd)

        _reject(reader, line, patch.object(os, "fsync", side_effect=sync_slot), full=True, calls=2)
        if order != [0, 1]:
            raise RuntimeError("Missing predecessor sync before failed save")
        expected = [before[0], block]
    else:
        raise ValueError("Unknown storage failure")

    console = reader.console
    console.screen(3, 1)
    warning = reader.frame()
    split = 137 * 1272
    if shown[:split] == warning[:split] or shown[split:] != warning[split:]:
        raise RuntimeError("Missing warning or changed page after failed save")
    console.expect(b"POWER standby cover\n", b"{")
    if reader.frame() == warning:
        raise RuntimeError("No standby frame after save failure")
    console.expect(b"POWER resumed\n", b"}")
    if reader.frame() != warning:
        raise RuntimeError("Wake lost the save warning")
    console.screen(4, 1, key=b"n")
    if reader.frame()[split:] == warning[split:]:
        raise RuntimeError("Reader did not advance after save rejection")
    console.screen(3, 1, key=b"p")
    if reader.frame() != warning or _pair(reader) != expected:
        raise RuntimeError("Lost warning or changed journal after failed save")
    return dict(warning_sha256=_hash(warning), displayed_sha256=_hash(shown),
                saved_sha256=_hash(expected[0]),
                other_sha256=_hash(expected[1]) if expected[1] is not None else None,
                resumed=True, continued=True, acknowledged=False)


def run():
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        binaries, starts, failures, cuts = set(), [], {}, []

        @contextmanager
        def launch(generation, page, marks, directory=root):
            with commit._boot(directory, len(starts) + 1, generation, page, marks) as (reader, digest):
                binaries.add(digest)
                starts.append(generation)
                yield reader

        for retry in (False, True):
            with launch(0, 1, 0) as reader:
                cuts.append(_first(reader, retry=retry))
        with launch(0, 1, 0) as reader:
            reader.save(b"r", 1, 1)
            reader.save(b"n", 2, 2)
            reader.save(b"b", 3, 2, 1)
            marked, pair = reader.frame(), _pair(reader)
            names = [path.name for path in reader.slots]

        # Isolate the missing-slot test. Keep both real sample files intact.
        branch = root / "single"
        copies = branch / "pairs"
        copies.mkdir(mode=0o700, parents=True)
        with (copies / names[0]).open("xb") as single:
            os.fchmod(single.fileno(), 0o600)
            single.write(pair[0])
        with _quota_on_create(names[1]), launch(3, 2, 1, branch) as reader:
            if reader.frame() != marked or _pair(reader) != [pair[0], None]:
                raise RuntimeError("Missing peer prevented recovery")
            failures["quota"] = _turn(reader, "quota")

        for stage in ("write", "prefix", "sync"):
            with launch(3, 2, 1) as reader:
                if reader.frame() != marked:
                    raise RuntimeError("Previous marked page changed after storage failure")
                failures[stage] = _turn(reader, stage)

        # A failed sync is ambiguous. In this run the complete bytes remain
        # readable in the Mac cache, even though no success reply was sent.
        with launch(4, 3, 1) as reader:
            if _hash(reader.frame()) != failures["sync"]["displayed_sha256"]:
                raise RuntimeError("Unexpected recovered page after sync failure")
            recovered = _pair(reader)
            line, _ = reader.console.checkpoint(b"p", 5, 2, 1)
            with patch.object(os, "pwrite", side_effect=AssertionError("Overwrote prior checkpoint")):
                _reject(reader, line, patch.object(os, "fsync", side_effect=OSError(errno.ENOSPC, "Full")),
                        full=True)
            reader.console.screen(2, 1)
            if _pair(reader) != recovered or reader.frame() == marked:
                raise RuntimeError("Prior checkpoint not preserved or missing read-only warning")
        with launch(4, 3, 1) as reader:
            if _pair(reader) != recovered:
                raise RuntimeError("Reopen replaced a recoverable record")
            reader.save(b"p", 5, 2, 1)
            final = _pair(reader)
        with launch(5, 2, 1) as reader:
            if reader.frame() != marked or _pair(reader) != final:
                raise RuntimeError("Repair failed to restore the bookmarked page")
        if len(binaries) != 1:
            raise RuntimeError("Reader changed during storage trial")
        return dict(simulation="passed", hardware_ready=False, physical_power_loss_verified=False,
                    reader_sha256=binaries.pop(), mmc_events=0, starts=starts, first_prefixes=cuts,
                    marked_sha256=_hash(marked), before=list(map(_hash, pair)), failures=failures,
                    sync_retry=list(map(_hash, recovered)), after=list(map(_hash, final)),
                    page=2, bookmarks=1, generation=5)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
