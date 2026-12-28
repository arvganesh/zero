"""Compare saved AO5 watchdog evidence offline, without opening any device."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import struct

from . import irq_map, ram_map


WDT = "/toprgu@10007000"
CONSYS = "/consys@18002000"
BASE = 0x10007000
SIZE = 0x1000
MAX_TREE = 512 << 10
MAX_LOG = 4 << 20
_SYSIRQ = struct.pack(">I", 1)
_GIC = struct.pack(">I", 4)
_COMPAT = b"mediatek,mt8512-wdt\0mediatek,mt6589-wdt\0syscon\0simple-mfd\0"
_EXPECTED = {
    "compatible": _COMPAT, "reg": struct.pack(">QQ", BASE, SIZE),
    "interrupts": struct.pack(">3I", 0, 57, 2),
    "registered-in-atf": struct.pack(">I", 1), "#reset-cells": struct.pack(">I", 1),
}


def _resources(data):
    # The reader already requires this CPU, GIC and SYSIRQ profile.
    # This also rejects duplicate handles, overridden parent routes and aliases.
    irq_map.validate(data)
    nodes = ram_map._nodes(data)
    wdt = nodes.get(WDT, {})
    if (any(wdt.get(key) != value for key, value in _EXPECTED.items())
            or wdt.keys() - _EXPECTED.keys() - {"phandle", "status"}
            or wdt.get("status", b"okay\0") not in (b"ok\0", b"okay\0")):
        raise ValueError("Unexpected or disabled AO5 watchdog resource")
    alias = False
    for path, props in nodes.items():
        if path == WDT:
            continue
        names = props.get("compatible", b"").split(b"\0")
        if (b"mediatek,mt8512-wdt" in names or b"mediatek,mt6589-wdt" in names
                or path.startswith("/toprgu@") and path.count("/") == 1):
            raise ValueError("Ambiguous watchdog controller")
        if path.count("/") != 1:
            continue
        if "interrupts-extended" in props:
            raise ValueError("Unexpected interrupt routing extension")
        if props.get("interrupt-parent", _SYSIRQ) in (_SYSIRQ, _GIC):
            irqs = props.get("interrupts", b"")
            if len(irqs) % 12 or any(kind == 0 and spi == 57
                                     for kind, spi, _ in struct.iter_unpack(">3I", irqs)):
                raise ValueError("Ambiguous AO5 watchdog interrupt")
        if "reg" not in props:
            continue
        reg = props["reg"]
        if not reg or len(reg) % 16:
            raise ValueError("Invalid top-level resource bounds")
        for index, (start, size) in enumerate(struct.iter_unpack(">QQ", reg)):
            if not size or start + size >= 1 << 64:
                raise ValueError("Invalid top-level resource range")
            if start < BASE + SIZE and BASE < start + size:
                # Connectivity also describes the first 256 bytes. Its
                # presence is significant when assessing exclusive use.
                if (alias or path != CONSYS or (index, start, size) != (1, BASE, 0x100)
                        or not reg.startswith(struct.pack(">QQ", 0x18002000, 0x1000))
                        or props.get("compatible") != b"mediatek,mt8512-consys\0"
                        or props.get("status", b"okay\0") not in (b"ok\0", b"okay\0")):
                    raise ValueError("Unexpected AO5 watchdog mapping")
                alias = True
    if not alias:
        raise ValueError("Missing captured connectivity subwindow")


_KICK = "[wdtk] kick watchdog"
_START = "watchdog0, mtk wdt start, wdd->status=8"
_ENABLED = "mtk-wdt 10007000.toprgu: Watchdog enabled (timeout=31 sec, nowayout=0)"
_RELATED = re.compile(r"\[wdt?k\]|mtk-wdt|watchdog[0-9]+\b|kick watchdog|mtk wdt", re.ASCII | re.I)
_ROW = re.compile(r"\[ *([0-9]{1,10})\.([0-9]{6})\] (.+)")


def _timing(text):
    """Summarize the observed 31-second Linux profile, without returning log text."""
    if (not isinstance(text, str) or not 0 < len(text) <= MAX_LOG
            or "\0" in text or len(text.encode("utf-8", errors="replace")) > MAX_LOG):
        raise ValueError("Expected a bounded saved kernel log")
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        raise ValueError("Invalid saved kernel line ending")
    # Probe emits two pings around the start message. Do not mistake their
    # small initial spacing for the later worker's nominal interval.
    startup = (_KICK, _START, _KICK, _ENABLED)
    count, previous, last_kick = 0, -1, -1
    intervals = []
    for line in text.split("\n"):
        if not _RELATED.search(line):
            continue
        row = _ROW.fullmatch(line)
        expected = startup[count] if count < len(startup) else _KICK
        if not row or row[3] != expected:
            raise ValueError("Unexpected or incomplete AO5 watchdog sequence")
        stamp = int(row[1]) * 1_000_000 + int(row[2])
        if stamp < previous or (expected == _KICK and stamp <= last_kick):
            raise ValueError("Non-monotonic watchdog timestamps")
        if count >= len(startup):
            intervals.append(stamp - last_kick)
        if expected == _KICK:
            last_kick = stamp
        previous = stamp
        count += 1
    if len(intervals) < 2:
        raise ValueError("Insufficient AO5 watchdog cadence evidence")
    intervals.sort()
    n = len(intervals)
    return dict(timeout_seconds=31, nowayout=False, start_status=8, kick_count=n + 2,
                startup_kicks=2, intervals=n, interval_min_us=intervals[0],
                interval_max_us=intervals[-1],
                interval_median_us=(intervals[(n - 1) // 2] + intervals[n // 2]) // 2,
                gaps_at_least_timeout=sum(delta >= 31_000_000 for delta in intervals))


def validate(tree: bytes, dmesg: str | None = None) -> dict:
    """Verify the recorded profile. This cannot measure a live deadline."""
    if not isinstance(tree, (bytes, bytearray)) or not 40 <= len(tree) <= MAX_TREE:
        raise ValueError("Invalid AO5 watchdog tree size")
    _resources(bytes(tree))
    return dict(hardware_ready=False, registered_in_atf=True,
                mmio=dict(base=BASE, size=SIZE, connectivity_alias_size=0x100),
                interrupt=dict(spi=57, intid=89, flags=2),
                stock_linux=None if dmesg is None else _timing(dmesg),
                handoff_owner_verified=False, handoff_remaining_us=None,
                expiry_sequence_verified=False)


def _read(path: Path, maximum: int) -> bytes:
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= maximum:
            raise ValueError
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode):
                raise ValueError
            data = stream.read(maximum + 1)
            after = os.fstat(fd)
            if (len(data) != before.st_size or after.st_size != before.st_size
                    or after.st_mtime_ns != before.st_mtime_ns
                    or not os.path.samestat(after, path.lstat())):
                raise ValueError
            return data
    except (ValueError, OSError):
        raise ValueError("Expected a bounded regular watchdog capture") from None


def saved(dtb: Path, log: Path) -> dict:
    """Read only the specified offline captures. Never return their contents."""
    data = _read(dtb, MAX_TREE)
    try:
        text = _read(log, MAX_LOG).decode("utf-8")
    except UnicodeError:
        raise ValueError("Expected a UTF-8 saved kernel log") from None
    return validate(data, text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path)
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(saved(args.dtb, args.log), indent=2))
    except ValueError as error:
        parser.error(str(error))
