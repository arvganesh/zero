"""Check the two eMMC boot areas in saved PW7 partition metadata, offline.

Linux reports size in 512-byte sectors. The read_only values describe the
block devices' sysfs ro flags at capture time. Node permissions, hardware
write protection and the ability to restore a device are separate questions.
No device node, boot image or backup is opened here.
"""
import re

from . import layout


AREA_SECTORS = 8192
_BOOT = ("mmcblk0boot0", "mmcblk0boot1")
_HEADER = re.compile(r"DEVICE (\S+) dev=(0|[1-9][0-9]*):(0|[1-9][0-9]*) ro=([01]) start=(\?|[0-9]+) sectors=([0-9]+)")


def audit(path=layout.PARTITIONS) -> dict:
    """Require the saved AO5 user area and both independent boot areas."""
    rows = layout._read(path, 64 * 1024)
    layout._partitions(rows)
    # Pin device numbers to this particular report format and machine.
    # RPMB can have the same sector count but is never a third boot area.
    minors = {"mmcblk0": 0, "mmcblk0boot0": 16, "mmcblk0boot1": 32, "mmcblk0rpmb": 48}
    minors.update({f"mmcblk0p{n}": n for n in range(1, len(layout.CAPTURE) + 1)})
    names, numbers = set(), set()
    current = None
    identities = set()
    for row in rows:
        if row.lstrip().startswith("DEVICE"):
            match = _HEADER.fullmatch(row)
            if not match:
                raise ValueError("Malformed device metadata")
            current, major, minor, ro, start, sectors = match.groups()
            if current in names or (major, minor) in numbers:
                raise ValueError("Duplicate device identity")
            names.add(current)
            numbers.add((major, minor))
            if current.startswith("mmcblk") or major == "252":
                if current not in minors or (major, minor) != ("252", str(minors[current])):
                    raise ValueError("Unexpected AO5 eMMC device number")
            if current in _BOOT and (ro, start, sectors) != ("1", "?", str(AREA_SECTORS)):
                raise ValueError("Unexpected boot area status or geometry")
        elif row.lstrip().startswith("DEVNAME"):
            if current is None or current in identities or row != "DEVNAME=" + current:
                raise ValueError("Misplaced or ambiguous device name")
            identities.add(current)
    if not identities.issuperset(_BOOT):
        raise ValueError("Missing boot area metadata")
    return dict(area_sectors=[AREA_SECTORS] * 2, sector_bytes=layout.SECTOR,
                area_bytes=[AREA_SECTORS * layout.SECTOR] * 2, read_only=[True, True],
                user_area_bytes=layout.CAPACITY * layout.SECTOR)
