"""Private host transport for the native RAM reader's two-slot checkpoints.

The guest sees both copies, including damaged ones. Independently check the
guest's next complete serial frame before updating only the older slot.
"""
from contextlib import ExitStack, contextmanager
import errno
import fcntl
import hashlib
import mmap
import os
from pathlib import Path
import re
import stat
import struct
import sys
import zlib

from . import battery, persistence

MAGIC = b"ZEROJNL1"
BLOCK = 512
BLANK = bytes(BLOCK)
FRAME = re.compile(rb"ZEROJNL1 (0|[1-9][0-9]?) ([0-9a-f]{1024})\n")
CONFIRMED_FRAME = re.compile(rb"ZEROJNL2 ([1-9][0-9]{0,9}) (0|[1-9][0-9]?) ([0-9a-f]{1024})\n")
ACK_OFFSET = 16  # One aligned word at 0x40400010, separate from the gauge.
FAILED = 1 << 31
CAPACITY_ERRORS = (errno.ENOSPC, errno.EDQUOT)
FULL_WARNING = ("Journal storage is full or over quota. Reading can continue without saving. "
                "Keep both copies, free space and reopen Zero.")


def key_for(edition_id):
    return hashlib.sha256(edition_id.encode("ascii")).digest()


def block_name(key, slot):
    return f"{key.hex()}.{slot}.jnl"


def _crc(block):
    return struct.pack("<I", zlib.crc32(block[:508]))


def _shape(block):
    saved = block[53]
    return (block[50] <= 2 and block[51] <= 1 and block[52] <= 1 and saved <= 48
            and not any(block[54 + 6 * saved:508]))


def _generation(block, slot, key, counts):
    magic, generation, identity, page, size, opened, _, saved = struct.unpack_from(
        "<8sQ32sHBBBB", block)
    if (magic != MAGIC or not generation or generation % 2 == slot or identity != key
            or not _shape(block) or block[508:] != _crc(block)):
        return None
    marks = struct.unpack_from(f"<{3 * saved}H", block, 54)
    if persistence.valid([page, size, opened, saved, *marks], counts):
        return generation
    return None


def _empty_or_torn_first(block, key):
    end = len(block.rstrip(b"\0"))
    if not end:
        return True
    identity = MAGIC + struct.pack("<Q", 1) + key
    expected = _crc(block)
    return (_shape(block) and block[:min(48, end)] == identity[:end]
            and block[508:] != expected and expected.startswith(block[508:end]))


def _latest(pair, key, counts):
    valid = [g for slot, block in enumerate(pair)
             if (g := _generation(block, slot, key, counts)) is not None]
    if len(valid) == 2 and abs(valid[0] - valid[1]) != 1:
        raise ValueError("Nonconsecutive journal generations")
    if valid:
        return max(valid)
    if pair[1] == BLANK and _empty_or_torn_first(pair[0], key):
        return 0
    raise ValueError("No recoverable journal slot")


def _sync(fd):
    os.fsync(fd)
    if hasattr(fcntl, "F_FULLFSYNC"):
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)


def _private(info, mode):
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != mode:
        raise ValueError(f"Journal must be private and user-owned (mode {mode:04o})")


def _local_path(directory):
    if not directory or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:/|^//", str(directory)):
        raise ValueError("Expected a private local journal directory")
    path = Path(directory).expanduser().absolute()
    folded = Path(str(path).casefold())
    excluded = ("/dev", "/volumes", "/system/volumes", "/network", "/net", "/mnt", "/media")
    if ".." in path.parts or any(folded.is_relative_to(base) for base in excluded):
        raise ValueError("Use a local journal folder outside mounted volumes")
    support = Path.home() / "Library/Application Support"
    if any(folded.is_relative_to(str(support / name).casefold()) for name in ("Zero", "InkLab")):
        raise ValueError("Use a journal directory separate from reader profiles")
    # macOS exposes the standard temporary folders through these aliases.
    if sys.platform == "darwin" and (path.is_relative_to("/tmp") or path.is_relative_to("/var")):
        path = Path("/private", *path.parts[1:])
    return path


@contextmanager
def profile(directory, *, confirmed=False):
    """Exclusively lock an explicit local directory for one simulator lifetime."""
    path = _local_path(directory)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        # Resolve relative to pinned parents. Never traverse a substituted link.
        fd = os.open("/", flags)
        stack.callback(os.close, fd)
        local = {os.fstat(fd).st_dev, Path.home().stat().st_dev}
        for part in path.parts[1:]:
            try:
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode) or info.st_dev not in local:
                    raise ValueError("Journal needs a local directory without symlinks")
            except FileNotFoundError:
                os.mkdir(part, mode=0o700, dir_fd=fd)
                os.fsync(fd)
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
            if os.fstat(fd).st_dev not in local:
                raise ValueError("Journal directory must be local")
        _private(os.fstat(fd), 0o700)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Journal directory already in use") from exc
        session = Session(fd, confirmed=confirmed)
        try:
            yield session
        finally:
            session.directory = None


def _check_file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > BLOCK:
        raise ValueError("Expected one private regular journal block of at most 512 bytes")
    _private(info, 0o600)


@contextmanager
def _slots(directory, key, *, create=False, read_only=False):
    if read_only and create:
        raise ValueError("Cannot create journal files while reading only")
    if directory is None:
        raise ValueError("Journal session closed")
    files, pair = [], []
    with ExitStack() as stack:
        for slot in range(2):
            name = block_name(key, slot)
            flags = (os.O_RDONLY if read_only else os.O_RDWR) | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                _check_file(os.stat(name, dir_fd=directory, follow_symlinks=False))
            except FileNotFoundError:
                if read_only:
                    # Only an absent name counts as blank. Propagate read,
                    # permission, identity and other validation failures.
                    files.append(None)
                    pair.append(BLANK)
                    continue
                if not create:
                    raise
                flags |= os.O_CREAT | os.O_EXCL
            fd = os.open(name, flags, 0o600, dir_fd=directory)
            stack.callback(os.close, fd)
            _check_file(os.fstat(fd))
            if flags & os.O_CREAT:
                os.ftruncate(fd, BLOCK)
                _sync(fd)
            raw = os.pread(fd, BLOCK + 1, 0)
            padded = raw.ljust(BLOCK, b"\0")
            if (len(raw) > BLOCK or len(raw) != os.fstat(fd).st_size
                    or (len(raw) < BLOCK and padded[508:] == _crc(padded))):
                raise ValueError("Ambiguous journal block length")
            files.append(fd)
            pair.append(padded)
        if create:
            os.fsync(directory)
        yield files, pair


def _identity(directory, key, files):
    # Padded bytes alone cannot distinguish a replaced or truncated slot.
    stamps = []
    for slot, fd in enumerate(files):
        if fd is None:
            try:
                os.stat(block_name(key, slot), dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                stamps.append(None)
                continue
            raise ValueError("Missing journal slot appeared during load")
        opened = os.fstat(fd)
        _check_file(opened)
        named = os.stat(block_name(key, slot), dir_fd=directory, follow_symlinks=False)
        if not os.path.samestat(opened, named):
            raise ValueError("Journal slot replaced during save")
        stamps.append((opened.st_dev, opened.st_ino, opened.st_size,
                       opened.st_mtime_ns, opened.st_ctime_ns))
    return stamps


class Session:
    def __init__(self, directory, *, confirmed=False):
        self.directory = directory
        self.ids = []
        self._books = []
        self._synced = set()
        self.confirmed = confirmed
        self.failed = False
        self.storage_full = False
        self.sequence = 0
        self._ack = None

    @contextmanager
    def confirmations(self, args, folder):
        """Give one guest a private RAM backend shared with the battery monitor."""
        if not self.confirmed:
            yield
            return
        if (self.directory is None or self._ack is not None or self.sequence
                or sys.byteorder != "little" or struct.calcsize("@I") != 4
                or any("memory-backend" in str(v) or v == "-mem-path" for v in args)):
            raise ValueError("Expected a fresh journal session without a RAM backend")
        path = _local_path(folder)
        if path.resolve() != path:
            raise ValueError("Expected a local simulator folder without symlinks")
        ram = path / "ram"
        with ExitStack() as stack:
            fd = os.open(ram, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            info = os.fstat(fd)

            def remove_ram():
                try:
                    if os.path.samestat(info, ram.lstat()):
                        ram.unlink()
                except FileNotFoundError:
                    pass

            stack.callback(remove_ram)
            _private(info, 0o600)
            os.ftruncate(fd, 1 << 30)
            page = stack.enter_context(mmap.mmap(fd, 4096, offset=battery.OFFSET))
            word = stack.enter_context(memoryview(page)[ACK_OFFSET:ACK_OFFSET + 4].cast("I"))
            escaped = str(ram).replace(",", ",,")
            args.extend(["-object", f"memory-backend-file,id=memory,size=1G,mem-path={escaped},share=on",
                         "-machine", "memory-backend=memory"])
            self._ack = word
            try:
                yield
            finally:
                self._ack = None

    def attach_book(self, path, volume):
        if self.failed:
            raise ValueError("Journal is no longer writable")
        header = volume[0][1]
        if len(header) > 4096 or len(header) < 18 or len(self.ids) >= 32:
            raise ValueError("Invalid journal volume header or shelf size")
        digest, counts = persistence.edition(path, volume)
        if not all(counts):
            raise ValueError("Invalid journal page counts")
        edition = f"{digest}.{sum(other.startswith(digest) for other in self.ids)}"
        key = key_for(edition)
        if not self.storage_full:
            try:
                with _slots(self.directory, key, create=True) as (files, pair):
                    stamps = _identity(self.directory, key, files)
            except OSError as error:
                if not self.confirmed or error.errno not in CAPACITY_ERRORS:
                    raise
                self.storage_full = True
                print(FULL_WARNING, file=sys.stderr)
        if self.storage_full:
            # Reload after a failed creation or sync. The other slot may
            # still contain the only complete checkpoint for this edition.
            with _slots(self.directory, key, read_only=True) as (files, pair):
                stamps = _identity(self.directory, key, files)
        volume[0] = (0, header.ljust(4096, b"\0") + b"ZEROPAIR" + key + b"".join(pair))
        self.ids.append(edition)
        self._books.append((key, counts, pair, stamps))

    def attach_shelf(self, header):
        if len(header) > 128:
            raise ValueError("Shelf header overlaps journal marker")
        return header.ljust(128, b"\0") + (b"ZEROACK01" if self.confirmed else b"ZEROPAIRS")

    def _store(self, key, pair, stamps, target, block, *, first):
        with _slots(self.directory, key) as (files, current):
            if current != pair or stamps != _identity(self.directory, key, files):
                raise ValueError("Journal changed while the simulator was running")
            fd = files[target]
            if not first and key not in self._synced:
                # A failed sync in the last process can leave a complete
                # newer record in cache. Confirm it before reusing its peer.
                previous = files[1 - target]
                _sync(previous)
                if (os.pread(previous, BLOCK + 1, 0) != pair[1 - target]
                        or stamps != _identity(self.directory, key, files)):
                    raise OSError("Cannot confirm recovered journal record")
            # Only an interrupted *first* save can have no other valid copy.
            # Clear its stale suffix before retrying with a different payload.
            # A second partial write must be a prefix over zeroes again.
            if first and (current[target] != BLANK or stamps[target][2] != BLOCK):
                os.ftruncate(fd, 0)
                os.ftruncate(fd, BLOCK)
                _sync(fd)
                if os.pread(fd, BLOCK + 1, 0) != BLANK:
                    raise OSError("Interrupted first journal reset")
            if os.pwrite(fd, block, 0) != BLOCK:
                raise OSError("Interrupted journal write")
            _sync(fd)
            if os.pread(fd, BLOCK + 1, 0) != block:
                raise OSError("Journal readback mismatch")
            updated = _identity(self.directory, key, files)
            if (updated[target][:2] != stamps[target][:2] or updated[target][2] != BLOCK
                    or updated[1 - target] != stamps[1 - target]):
                raise ValueError("Journal changed during save")
        pair[target] = block
        stamps[:] = updated
        self._synced.add(key)

    def consume(self, line):
        if not line.startswith(b"ZEROJNL"):
            return False
        if self.failed or self.directory is None:
            raise ValueError("Journal is no longer writable")
        if self.confirmed:
            frame = CONFIRMED_FRAME.fullmatch(line)
            if (not frame or self._ack is None or self._ack[0] != 0
                    or int(frame[1]) != self.sequence + 1 or int(frame[1]) >= FAILED):
                raise ValueError("Invalid journal confirmation frame or sequence")
            sequence = int(frame[1])
            index, payload = frame[2], frame[3]
        else:
            if line.startswith(MAGIC + b" ") and not line.endswith(b"\n"):
                return True  # Interrupted legacy UART frame.
            frame = FRAME.fullmatch(line)
            if not frame:
                raise ValueError("Invalid journal frame")
            index, payload = frame[1], frame[2]
        if int(index) >= len(self._books):
            raise ValueError("Invalid journal book index")
        key, counts, pair, stamps = self._books[int(index)]
        block = bytes.fromhex(payload.decode("ascii"))
        latest = _latest(pair, key, counts)
        target = latest % 2
        if _generation(block, target, key, counts) != latest + 1:
            raise ValueError("Invalid or out-of-order journal checkpoint")
        already_warned = self.storage_full
        if self.storage_full:
            # Reject the first change through the normal guest protocol.
            # This shows the warning and freezes writes for the whole shelf.
            self.failed = True
        else:
            try:
                self._store(key, pair, stamps, target, block, first=latest == 0)
            except (OSError, ValueError) as error:
                if not self.confirmed:
                    raise
                self.failed = True
                self.storage_full = isinstance(error, OSError) and error.errno in CAPACITY_ERRORS
        if self.confirmed:
            # One aligned native uint32 store on the little-endian host. The
            # guest clears it before sending the next serial request.
            self.sequence = sequence
            self._ack[0] = sequence | (FAILED if self.failed else 0)
            if self.failed and not already_warned:
                print(FULL_WARNING if self.storage_full else
                      "Zero could not confirm the save. Reading can continue without saving.",
                      file=sys.stderr)
        return True
