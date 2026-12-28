"""One private front-light preference record per existing reader profile."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import secrets
import stat
import struct
import zlib

from stock.arm32 import private_file
from . import journal

NAME = "frontlight.bin"
_MAGIC = b"ZEROLIT1"
_RECORD = struct.Struct("<8sII")
_TAG = 0x5a400000
DEFAULT = _TAG | 24 | (8 << 10) | (12 << 15)


def valid(word):
    """Day brightness, day warmth, dark brightness and dark warmth, 5 bits each."""
    return (type(word) is int and word >> 20 == _TAG >> 20
            and all(((word >> shift) & 31) <= 24 for shift in (0, 5, 10, 15)))


def _encode(word):
    head = _MAGIC + struct.pack("<I", word)
    return head + struct.pack("<I", zlib.crc32(head))


@contextmanager
def _profile(directory, *, snapshot=False):
    if not directory or not isinstance(directory, (str, Path)) or ":/" in str(directory):
        raise ValueError("Expected an existing local reader profile")
    folder = Path(directory).expanduser().absolute()
    if Path(str(folder).casefold()).is_relative_to("/volumes"):
        raise ValueError("Expected a local reader profile")
    *parts, _ = private_file._parts(folder / NAME)
    # Journal sessions may already own the directory lock. Pin and recheck its
    # entire path instead of taking another lock or creating any directories.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as handles:
        fd = os.open("/", flags)
        handles.callback(os.close, fd)
        local = {os.fstat(fd).st_dev, Path.home().stat().st_dev}
        edges = []
        for part in parts:
            info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_dev not in local:
                raise ValueError("Unexpected reader profile path")
            edges.append((fd, part, info))
            fd = os.open(part, flags, dir_fd=fd)
            handles.callback(os.close, fd)
            if not os.path.samestat(info, os.fstat(fd)):
                raise ValueError("Reader profile changed while opening")

        def verify():
            for parent, name, original in edges:
                if not os.path.samestat(original, os.stat(name, dir_fd=parent, follow_symlinks=False)):
                    raise ValueError("Reader profile moved")
            info = os.fstat(fd)
            # SQLite uses the user's ordinary directory creation mask.
            if snapshot:
                private_file._private(info, (0o500, 0o700))
            elif info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & ~0o055 != 0o700:
                raise ValueError("Expected a user-owned reader profile")

        verify()
        yield fd, verify
        verify()


def _stamp(info, directory, *, snapshot=False):
    modes = (0o400, 0o600) if snapshot else (0o600,)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_dev != os.fstat(directory).st_dev or info.st_uid != os.getuid()
            or info.st_size != _RECORD.size or stat.S_IMODE(info.st_mode) not in modes):
        raise ValueError("Invalid front-light preference file")
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns


def _current(directory, *, snapshot=False):
    try:
        named = os.stat(NAME, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return _stamp(named, directory, snapshot=snapshot)


def _read(directory, *, snapshot=False):
    before = _current(directory, snapshot=snapshot)
    if before is None:
        return None, DEFAULT
    fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        data = os.pread(fd, _RECORD.size + 1, 0)
        if (_stamp(os.fstat(fd), directory, snapshot=snapshot) != before
                or _current(directory, snapshot=snapshot) != before):
            raise ValueError("Front-light preferences changed during read")
    finally:
        os.close(fd)
    if len(data) != _RECORD.size:
        raise ValueError("Incomplete front-light preferences")
    _, word, _ = _RECORD.unpack(data)
    if not valid(word) or data != _encode(word):
        raise ValueError("Damaged front-light preferences")
    return before, word


def load(directory):
    """Use defaults for a disabled profile or a missing preference record."""
    if directory is None:
        return DEFAULT
    with _profile(directory) as (folder, _):
        return _read(folder)[1]


def save(directory, word):
    """Publish a checked record atomically, keeping the previous one on write failure."""
    if not valid(word):
        raise ValueError("Invalid front-light settings")
    if directory is None:
        return
    with _profile(directory) as (folder, verify):
        before, old = _read(folder)
        if before is not None and old == word:
            return
        data = _encode(word)
        temp = ".frontlight-" + secrets.token_hex(12)
        fd = os.open(temp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=folder)
        with os.fdopen(fd, "r+b", buffering=0):
            try:
                _publish(folder, fd, temp, data, before, verify)
            finally:
                try:
                    named = os.stat(temp, dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
                    named = None
                if named is not None and os.path.samestat(named, os.fstat(fd)):
                    os.unlink(temp, dir_fd=folder)
        os.fsync(folder)
        if _read(folder)[1] != word:
            raise OSError("Front-light preference publication failed")


def _publish(folder, fd, temp, data, before, verify):
    if os.pwrite(fd, data, 0) != len(data):
        raise OSError("Short front-light preference write")
    journal._sync(fd)
    if os.pread(fd, len(data) + 1, 0) != data:
        raise OSError("Front-light preference readback failed")
    verify()
    named = os.stat(temp, dir_fd=folder, follow_symlinks=False)
    if (_stamp(named, folder) != _stamp(os.fstat(fd), folder)
            or _current(folder) != before):
        raise ValueError("Front-light preferences changed before save")
    if before is None:
        os.link(temp, NAME, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    else:
        os.replace(temp, NAME, src_dir_fd=folder, dst_dir_fd=folder)
