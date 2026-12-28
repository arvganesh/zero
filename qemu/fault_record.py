"""Check the ARM32 simulator's terminal fault record without exposing RAM."""
from contextlib import ExitStack, contextmanager
import mmap
import os
from pathlib import Path
import stat
import struct
import sys


OFFSET = 0x2FFFC0
ADDRESS = 0x40000000 + OFFSET
MAGIC = 0x5A464C31
SIZE = 16
_TASKS = {0: "reader", 1: "hash", 2: "panel", 3: "input", 4: "card", 255: "kernel"}
_CAUSES = {2: "undefined instruction", 3: "instruction abort", 4: "data abort",
           5: "invalid system call", 6: "watchdog timeout", 7: "UART status timeout",
           8: "unhandled vector or translation fault", 9: "virtual USB import failed",
           10: "high RAM translation table mismatch"}


def decode(data: bytes) -> dict | None:
    """Accept only a blank slot or a fully committed terminal fault."""
    if not isinstance(data, (bytes, bytearray)) or len(data) != SIZE:
        raise ValueError("Invalid Zero fault record size")
    if not any(data):
        return None
    magic, info, inverse, footer = struct.unpack("<4I", data)
    if magic != MAGIC or magic ^ footer != 0xFFFFFFFF or info ^ inverse != 0xFFFFFFFF:
        raise ValueError("Incomplete or corrupt Zero fault record")
    # Leave the reserved high byte in generation so nonzero values fail.
    generation, task, code = info >> 16, (info >> 8) & 255, info & 255
    if not ((task == 0 and generation == 0 and 2 <= code <= 5)
            or (1 <= task <= 4 and generation == 3 and 2 <= code <= 6)
            or (task == 255 and generation == 0 and code in (2, 3, 4, 7, 8, 9, 10))):
        raise ValueError("Unexpected Zero terminal fault type")
    return dict(task=_TASKS[task], cause=_CAUSES[code], generation=generation, code=code)


def _snapshot(ram):
    """Take a bounded read before launch or after exit, never during execution."""
    path = Path(ram).absolute()
    # Standard macOS temp paths may begin with one of these system aliases.
    if sys.platform == "darwin" and path.parts[1:2] in (("tmp",), ("var",)):
        path = Path("/private", *path.parts[1:])
    try:
        if path.resolve(strict=True) != path:
            raise ValueError
        with ExitStack() as stack:
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, directory)
            parent = os.fstat(directory)
            if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
                raise ValueError
            info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            stack.callback(os.close, fd)
            opened = os.fstat(fd)
            if (not os.path.samestat(info, opened) or opened.st_nlink != 1
                    or opened.st_uid != os.getuid() or opened.st_size < OFFSET + SIZE):
                raise ValueError
            # macOS ARM64 and x86 hosts have different mmap alignment.
            start = OFFSET % mmap.ALLOCATIONGRANULARITY
            with mmap.mmap(fd, start + SIZE, access=mmap.ACCESS_READ, offset=OFFSET - start) as page:
                return (opened.st_dev, opened.st_ino, opened.st_size), page[start:start + SIZE]
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError("Cannot verify private Zero fault record backing") from None


@contextmanager
def watch(ram):
    """Report guest failure only when the simulator returned normally."""
    if ram is None:
        yield
        return
    identity, initial = _snapshot(ram)
    if any(initial):
        raise RuntimeError("Stale Zero fault record before launch")
    yield
    final, data = _snapshot(ram)
    if final != identity:
        raise RuntimeError("Zero fault record backing changed during launch")
    try:
        report = decode(data)
    except ValueError:
        raise RuntimeError("Invalid Zero terminal fault record") from None
    if report is not None:
        raise RuntimeError(f"Zero terminal fault in {report['task']} "
                           f"(generation {report['generation']}): {report['cause']}")
