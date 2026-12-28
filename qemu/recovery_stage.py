"""Locate the observed recovery prompt in the archived AO5 Linux startup.

Only the catalogued simulator boot image and serial messages are inspected.
No archive entry is extracted, run or sent to the reader.
"""
import io
import re
import stat

from stock.arm32 import kernel_profile
from . import stock_geometry as stock


PROMPT = b"Press [ENTER] for recovery menu"
INIT = b"Run /init as init process"
PROGRAM = b"bin/recovery-util"


def _check_initrd(data):
    """Verify the init link and prompt in one bounded newc archive."""
    offset = 0
    paths = set()
    for _ in range(4096):
        head = data[offset:offset+110]
        if not re.fullmatch(b"070701[0-9a-fA-F]{104}", head):
            raise ValueError("Invalid initial filesystem record")
        mode, size, length = (int(head[i:i+8], 16) for i in (14, 54, 94))
        end = offset + 110 + length
        start = (end + 3) & ~3
        pos = (start + size + 3) & ~3
        name = data[offset+110:end-1]
        if (not 2 <= length <= 1024 or pos > len(data) or data[end-1] or b"\0" in name
                or name in paths or any(data[end:start]) or any(data[start+size:pos])):
            raise ValueError("Invalid or duplicate initial filesystem entry")
        if name == b"TRAILER!!!":
            if (size or any(data[pos:]) or not {PROGRAM, b"init"} <= paths
                    or data.count(PROMPT) != 1):
                raise ValueError("Missing or ambiguous recovery program")
            return
        if name == b"init" and (not stat.S_ISLNK(mode) or data[start:start+size] != PROGRAM):
            raise ValueError("Unexpected init link")
        if name == PROGRAM and (not stat.S_ISREG(mode) or not mode & 0o111
                                or data[start:start+6] != b"\x7fELF\x01\x01"
                                or PROMPT not in data[start:start+size]):
            raise ValueError("Missing prompt in the init program")
        paths.add(name)
        offset = pos
    raise ValueError("No bounded initial filesystem trailer")


def archived():
    out = io.BytesIO()
    stock._copy("boot.img", out)
    data = out.getvalue()
    profile = kernel_profile._match(data)
    tree = kernel_profile._tree(data, 2048)
    if profile["configuration"] != "conf-mt8113-ao5" or data.count(PROMPT) != 1:
        raise ValueError("Unexpected AO5 recovery prompt count")
    _check_initrd(tree["/images/ramdisk"]["data"])
    return dict(init_link="/bin/recovery-util", prompt_in_initrd=True,
                requires_running_linux=True, independent_restore_verified=False)


def after_init(linux):
    """A prompt for a Linux utility cannot establish a pre-kernel restore."""
    milestones = (b"Starting kernel ...", INIT, PROMPT, stock.LOOP)
    if any(linux.count(key) != 1 for key in milestones):
        raise RuntimeError("Missing or repeated archived Linux recovery milestone")
    positions = [linux.index(key) for key in milestones]
    if positions != sorted(positions):
        raise RuntimeError("Recovery prompt outside the Linux init phase")
    return True
