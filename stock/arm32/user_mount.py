"""Cross-check the saved AO5 loop and user mounts without opening a device."""
import json
import re

from . import layout

DMESG = layout.ROOT.parent / "pw7-diagnostics" / "dmesg.txt"
START, END, LABEL = layout.CAPTURE[9]
OFFSET = 8192
LOOP_START = START + OFFSET // layout.SECTOR
LOOP_SECTORS = END - LOOP_START

_RELEVANT = re.compile(r"\b(?:loop/?0|mmcblk0p10)\b|/mnt(?:-us|/(?:us|userstore|base-us))\b",
                       re.IGNORECASE)
_TIMESTAMP = re.compile(r"\[ *([0-9]{1,9})\.([0-9]{6})\] (.+)")


def _boot(rows):
    # The saved kernel logged two loop setups. Only the first explicitly
    # identifies the backing partition and offset. Require both observations
    # to agree, including order, so a later reconfiguration cannot be hidden.
    full = f"loop0: detected capacity change from 0 to {END - START}"
    short = f"loop0: detected capacity change from {END - START} to {LOOP_SECTORS}"
    mounted = "EXT4-fs (loop0): mounted filesystem with ordered data mode. Opts: "
    expected = [
        full, short,
        f"INFO:Setup loop device /dev/loop0 for /dev/mmcblk0p10 + {OFFSET}",
        mounted + ". Quota mode: none.",
        "INFO:Mounted /mnt-us (/dev/loop0) fs_type=ext4",
        full, short,
        mounted + "errors=remount-ro. Quota mode: none.",
    ]
    last = (-1, -1)
    events = []
    for line in rows:
        if not _RELEVANT.search(line):
            continue
        match = _TIMESTAMP.fullmatch(line)
        if not match:
            raise ValueError("Malformed loop evidence")
        stamp = int(match[1]), int(match[2])
        if stamp < last:
            raise ValueError("Reordered loop evidence")
        last = stamp
        events.append(match[3])
    if events != expected:
        raise ValueError("Missing or inconsistent AO5 loop history")


def _mounts(rows):
    # Check all ten labels and extents, including the userdata device
    # section that binds start, size, partition number and name together.
    layout._partitions(rows)
    if rows.count("MOUNTS") != 1:
        raise ValueError("Missing or ambiguous mount table")
    mounts = rows.index("MOUNTS")
    devices = rows[:mounts]
    loop = f"DEVICE loop0 dev=7:0 ro=0 start=? sectors={LOOP_SECTORS}"
    user = f"DEVICE mmcblk0p10 dev=252:10 ro=0 start={START} sectors={END - START}"
    if devices.count(loop) != 1 or devices.count(user) != 1:
        raise ValueError("Missing or conflicting user device")
    names = [i for i, row in enumerate(rows) if row.lstrip().startswith("DEVNAME=loop0")]
    if names != [devices.index(loop) + 1] or rows[names[0]] != "DEVNAME=loop0":
        raise ValueError("Missing or conflicting loop identity")
    actual = []
    for i, line in enumerate(rows):
        kind = line.lstrip()
        if kind.startswith("DEVICE"):
            if i > mounts or (line not in (loop, user) and
                              re.search(r"\bloop0\b| dev=(?:7:0|252:10) ", line)):
                raise ValueError("Inconsistent device or mount section")
        if line == "MOUNTS" or not kind.startswith("MOUNT"):
            continue
        if i < mounts or not re.fullmatch(r"MOUNT \S+ \S+ \S+ \S+", line):
            raise ValueError("Malformed mount entry")
        if _RELEVANT.search(line) or " fuse.fsp " in line:
            actual.append(line)
    if sorted(actual) != sorted((
        "MOUNT /dev/loop/0 /mnt/userstore ext4 rw,",
        "MOUNT /dev/loop/0 /mnt/base-us ext4 rw,",
        "MOUNT fsp /mnt/us fuse.fsp rw,nosuid,nodev,noexec,",
    )):
        raise ValueError("Missing or conflicting user mounts")


def report(dmesg=DMESG, partitions=layout.PARTITIONS):
    """Expose only verified geometry and mode flags from a matching pair of logs."""
    log = layout._read(dmesg, 4 << 20, optional=True)
    devices = layout._read(partitions, 64 << 10, optional=True)
    if log is None and devices is None:
        return {"capture": "missing"}
    if log is None or devices is None:
        raise ValueError("Incomplete AO5 user mount evidence")
    if not log or not devices or OFFSET % layout.SECTOR:
        raise ValueError("Invalid AO5 user mount evidence")
    _boot(log)
    _mounts(devices)
    return dict(capture="matched", partition=10, label=LABEL, sector_bytes=layout.SECTOR,
                partition_start=START, partition_sectors=END - START, offset_bytes=OFFSET,
                loop_start=LOOP_START, loop_sectors=LOOP_SECTORS, end_sector_exclusive=END,
                filesystem="ext4", data_mode="ordered",
                mounts=dict(base_us="ext4", userstore="ext4", us="fuse.fsp", us_noexec=True),
                superblock_verified=False, features_verified=False, gpt_verified=False,
                hardware_ready=False)


if __name__ == "__main__":
    try:
        print(json.dumps(report(), indent=2))
    except ValueError as error:
        raise SystemExit(str(error)) from None
