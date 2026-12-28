"""Private, fixed-size storage for the simulated Zero journal device.

Bind the writable image to the complete packed shelf. QEMU receives two
descriptors for one verified file, for its initial probe and writable open.
It never has to look up the path again. Only QEMU writes the data sectors.
"""
from contextlib import ExitStack, contextmanager
import ctypes
from dataclasses import dataclass
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import stat
import struct
import sys
import zlib

from stock.arm32 import private_file
from . import journal, light_profile, ram_shelf, retained, slot_map

IMAGE_MAGIC = b"ZERONVM1"
MARKER = b"ZERONVM01"
HEADER = journal.BLOCK
SIZE = HEADER + retained.SIZE
NAME = "journal.nvm"
_MARK = slice(ram_shelf.HEADER + 128, ram_shelf.HEADER + 137)
_ID = slice(ram_shelf.HEADER + 144, ram_shelf.HEADER + 176)


def _sealed(data):
    struct.pack_into("<I", data, 16, zlib.crc32(memoryview(data)[ram_shelf.HEADER:]))
    return bytes(data)


def _header(identity):
    if identity == bytes(32):
        raise ValueError("Missing journal shelf ID")
    return (IMAGE_MAGIC + identity).ljust(HEADER, b"\0")


def prepare(plain_packed_shelf):
    """Build a device-enabled shelf and its empty 65-sector image."""
    original = retained.prepare(plain_packed_shelf)
    identity = hashlib.sha256(original).digest()
    data = bytearray(original)
    data[_MARK] = MARKER
    data[_ID] = identity
    return _sealed(data), _header(identity) + bytes(retained.SIZE)


def as_retained(shelf):
    """Validate transport and binding before exposing the original edition keys."""
    if not isinstance(shelf, (bytes, bytearray)) or len(shelf) > ram_shelf.CAPACITY:
        raise ValueError("Expected a bounded packed shelf")
    raw = bytes(shelf)
    slot_map._check_shelf(raw)
    if raw[_MARK] != MARKER or raw[_ID] == bytes(32):
        raise ValueError("Invalid journal device marker or shelf ID")
    data = bytearray(raw)
    data[_MARK] = retained.MARKER
    data[_ID] = b" " * 32
    original = _sealed(data)
    if hashlib.sha256(original).digest() != raw[_ID]:
        raise ValueError("Journal shelf ID does not match the packed shelf")
    retained._layout(original, True)
    return original


def _inspect(original, header, image):
    if not isinstance(image, (bytes, bytearray)) or len(image) != SIZE:
        raise ValueError("Expected a 65-sector journal image")
    raw = bytes(image)
    if raw[:HEADER] != header:
        raise ValueError("Invalid journal header or different shelf. To move progress, see python3 -m qemu.change_shelf --help")
    return retained.inspect(original, raw[HEADER:])


def inspect(shelf, image):
    """Inspect a complete frozen image, allowing a recoverable torn record."""
    original = as_retained(shelf)
    return _inspect(original, _header(hashlib.sha256(original).digest()), image)


@dataclass(frozen=True)
class Store:
    path: Path
    fd: int
    probe_fd: int

    @property
    def fds(self):
        """Supply both descriptors to subprocess via pass_fds."""
        return self.fd, self.probe_fd

    def qemu_args(self):
        # macOS combines flock and byte-range locks. Keep our inherited
        # whole-image lock instead of letting QEMU compete with it.
        return ["-add-fd", f"fd={self.fd},set=1,opaque=journal",
                "-add-fd", f"fd={self.probe_fd},set=1,opaque=probe",
                "-drive", "if=pflash,index=0,format=raw,file=/dev/fdset/1,file.locking=off"]


def _check(info, directory, *, snapshot=False):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_size != SIZE or info.st_dev != os.fstat(directory).st_dev):
        raise ValueError("Expected a private single-link 65-sector journal file")
    private_file._private(info, (0o400, 0o600) if snapshot else (0o600,))


def _lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise ValueError("Close the reader before taking a profile snapshot") from exc


@contextmanager
def _source(folder, shelf):
    # A typo or missing file must never initialize an empty replacement.
    path = journal._local_path(folder)
    with light_profile._profile(path, snapshot=True) as (directory, verify_folder), ExitStack() as stack:
        mode = stat.S_IMODE(os.fstat(directory).st_mode)
        _lock(directory)
        info = os.stat(NAME, dir_fd=directory, follow_symlinks=False)
        _check(info, directory, snapshot=True)
        stamp = private_file._snapshot(info)
        fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        stack.callback(os.close, fd)
        _lock(fd)
        if private_file._snapshot(os.fstat(fd)) != stamp:
            raise ValueError("Journal changed during open")
        image = os.pread(fd, SIZE + 1, 0)
        inspect(shelf, image)
        light = light_profile._read(directory, snapshot=True)

        def verify():
            verify_folder()
            journal._private(os.fstat(directory), mode)
            named = os.stat(NAME, dir_fd=directory, follow_symlinks=False)
            _check(named, directory, snapshot=True)
            if (private_file._snapshot(named) != stamp or private_file._snapshot(os.fstat(fd)) != stamp
                    or os.pread(fd, SIZE + 1, 0) != image or light_profile._read(directory, snapshot=True) != light):
                raise ValueError("Source profile changed during use")

        verify()
        try:
            yield directory, image, light[1] if light[0] is not None else None, verify
        finally:
            verify()


@contextmanager
def snapshot(directory, shelf):
    """Hold a validated, read-only journal and light snapshot without creating or syncing files."""
    with _source(directory, shelf) as (_, image, light, _):
        yield image, light_profile.DEFAULT if light is None else light


def _publish(directory, temp, destination=NAME):
    # Never expose a two-link image. A crash between link and unlink would
    # otherwise leave even a complete first image permanently inadmissible.
    if sys.platform == "darwin":
        symbol, flag = "renameatx_np", 4  # RENAME_EXCL
    elif sys.platform == "linux":
        symbol, flag = "renameat2", 1  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "Exclusive journal creation unavailable")
    rename = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "Exclusive journal creation unavailable")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(temp), directory, os.fsencode(destination), flag):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _create(directory, header):
    # Publish a complete image only if the fixed name is still unused. Avoid
    # truncating or replacing a previous store even on a failed first launch.
    temp = ".journal-" + secrets.token_hex(12)
    fd = os.open(temp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                 dir_fd=directory)
    published = False
    try:
        initial = header + bytes(retained.SIZE)
        if os.pwrite(fd, initial, 0) != SIZE:
            raise OSError("Short journal creation write")
        journal._sync(fd)
        _check(os.fstat(fd), directory)
        if os.pread(fd, SIZE + 1, 0) != initial:
            raise OSError("Journal creation readback failed")
        info = os.fstat(fd)
        if not os.path.samestat(info, os.stat(temp, dir_fd=directory, follow_symlinks=False)):
            raise ValueError("Journal file changed before publication")
        _publish(directory, temp)
        published = True
        return info
    finally:
        try:
            if not published:
                try:
                    named = os.stat(temp, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    if os.path.samestat(os.fstat(fd), named):
                        os.unlink(temp, dir_fd=directory)
        finally:
            os.close(fd)


def _verify(directory, store, original, header):
    parent = os.fstat(directory)
    journal._private(parent, 0o700)
    if not os.path.samestat(parent, store.path.parent.lstat()):
        raise ValueError("Journal directory changed during use")
    named = os.stat(NAME, dir_fd=directory, follow_symlinks=False)
    _check(named, directory)
    for fd in store.fds:
        if not os.path.samestat(named, os.fstat(fd)):
            raise ValueError("Journal file changed during use")
    _inspect(original, header, os.pread(store.fd, SIZE + 1, 0))


@contextmanager
def open_store(directory, shelf):
    """Hold the profile and image locks until the simulator has exited.

    The parent directory walk, owner checks and lock are shared with the
    ordinary journal. An inherited image lock also excludes another opener
    if a simulator outlives its parent.
    """
    original = as_retained(shelf)
    header = _header(hashlib.sha256(original).digest())
    path = journal._local_path(directory)
    with journal.profile(path) as session, ExitStack() as stack:
        parent = session.directory
        try:
            info = os.stat(NAME, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            info = _create(parent, header)
        _check(info, parent)
        handles = []
        for mode in (os.O_RDWR, os.O_RDONLY):
            fd = os.open(NAME, mode | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            stack.callback(os.close, fd)
            if not os.path.samestat(info, os.fstat(fd)):
                raise ValueError("Journal file changed during open")
            handles.append(fd)
        store = Store(path / NAME, *handles)
        try:
            fcntl.flock(store.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Journal image already in use") from exc
        # A previous guest can have written a valid-looking record before
        # its flush failed. Sync the backing file before the next handoff.
        journal._sync(store.fd)
        _verify(parent, store, original, header)
        # Retry a previous launch's interrupted directory sync before
        # allowing the guest to acknowledge a save in this image.
        os.fsync(parent)
        yield store
        _verify(parent, store, original, header)
