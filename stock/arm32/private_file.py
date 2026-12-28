"""Bounded, descriptor-relative reads of private local backup evidence."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import sys


MAX_READ = 8 << 20
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW


@contextmanager
def _redact():
    try:
        yield
    except (OSError, TypeError, ValueError, OverflowError, RuntimeError):
        raise ValueError("Invalid, inaccessible or changed private evidence") from None


def _parts(path):
    path = Path(path)
    if ".." in path.parts or path.anchor == "//":
        raise ValueError
    path = path.absolute()
    folded = Path(str(path).casefold())
    if len(path.parts) < 3 or any(folded.is_relative_to(prefix) for prefix in (
        "/dev", "/proc", "/sys", "/system/volumes", "/net",
        "/network", "/mnt", "/media", "/private/var/automount",
    )):
        raise ValueError
    # Never resolve an arbitrary link. Only substitute the system temporary
    # prefixes on macOS and check the remainder with openat/O_NOFOLLOW.
    if sys.platform == "darwin" and any(path.is_relative_to(prefix)
                                        for prefix in ("/tmp", "/var/tmp", "/var/folders")):
        alias = path.parts[1]
        if os.readlink("/" + alias) not in ("private/" + alias, "/private/" + alias):
            raise ValueError
        path = Path("/private", *path.parts[1:])
    return path.parts[1:]


def _private(info, modes):
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) not in modes:
        raise ValueError


def _snapshot(info):
    _private(info, (0o400, 0o600))
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _walk(stack, parents):
    directory = os.open("/", _DIR)
    stack.callback(os.close, directory)
    ancestry = []
    for part in parents:
        info = os.stat(part, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError
        child = os.open(part, _DIR, dir_fd=directory)
        stack.callback(os.close, child)
        if not os.path.samestat(info, os.fstat(child)):
            raise ValueError
        ancestry.append((directory, part, info))
        directory = child
    return directory, ancestry


def _check_ancestry(ancestry):
    for parent, part, original in ancestry:
        named = os.stat(part, dir_fd=parent, follow_symlinks=False)
        if not os.path.samestat(original, named):
            raise ValueError


def destination_stats(path):
    """Inspect only the selected directory and its filesystem, never its contents."""
    with _redact(), ExitStack() as stack:
        directory, ancestry = _walk(stack, _parts(path))
        _private(os.fstat(directory), (0o700,))
        stats = os.fstatvfs(directory)
        _check_ancestry(ancestry)
        _private(os.fstat(directory), (0o700,))
        return stats


@contextmanager
def open_checked(path: Path, *, exact_size: int | None = None, max_size: int | None = None):
    """Yield read_at(offset, length), with read_at.size set to the initial byte count.

    Select a local file, including a private copy on a mounted disk. The
    caller chooses the volume. No mount enumeration or discovery is done.
    The file and direct parent must be private to the current user. Keep
    all directory descriptors open and verify every named edge as well as
    the file descriptor before and after reads and at normal context exit.
    """
    with ExitStack() as stack:
        with _redact():
            for limit in (exact_size, max_size):
                if limit is not None and (type(limit) is not int or limit < 0):
                    raise ValueError
            *parents, name = _parts(path)
            directory, ancestry = _walk(stack, parents)
            _private(os.fstat(directory), (0o500, 0o700))
            initial = os.stat(name, dir_fd=directory, follow_symlinks=False)
            snapshot = _snapshot(initial)
            size = initial.st_size
            if ((exact_size is not None and size != exact_size)
                    or (max_size is not None and size > max_size)):
                raise ValueError
            fd = os.open(name, _FILE, dir_fd=directory)
            stack.callback(os.close, fd)

        def verify():
            _check_ancestry(ancestry)
            _private(os.fstat(directory), (0o500, 0o700))
            named = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if _snapshot(os.fstat(fd)) != snapshot or _snapshot(named) != snapshot:
                raise ValueError

        def read_at(offset, length):
            with _redact():
                if (not active or type(offset) is not int or type(length) is not int
                        or offset < 0 or not 0 <= length <= MAX_READ or offset + length > size):
                    raise ValueError
                verify()
                data = os.pread(fd, length, offset)
                if len(data) != length:
                    raise ValueError
                verify()
                return data

        read_at.size = size
        with _redact():
            verify()
        active = True
        try:
            yield read_at
        finally:
            active = False
            with _redact():
                verify()
