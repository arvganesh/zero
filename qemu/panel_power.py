"""Cross-check recorded AO5 display power and waveform loading, entirely offline."""
import argparse
import json
from pathlib import Path
import re
import stat

from . import panel_power_map

# Only compare events observed in the saved boot. These are dimensionless
# log fields here. They must never be used as a programming table.
INTEREST = re.compile(r"fiti|fp993|epd-pmic|epd-en-ts|xon_|nightmode_delay|waveform|/mnt/wfm|"
                      r"mmcblk0p2\b|\.bin\.gz|enter hwtcon probe|sw_hgd|hwtcon_v2\.ko", re.I)
STAMP = re.compile(r"\[ *([0-9]{1,9})\.([0-9]{6})\] (.+)")
SETTING = re.compile(r"fiti_update_setting\([0-9]{1,5}\), XON_DELAY=([0-9]{1,6}), XON_LEN=([0-9]{1,6}), "
                     r"VGH_EXT=([0-9]{1,6}), VGHNM_EXT=([0-9]{1,6}), VDD_nightmode_delay=([0-9]{1,6})")
FOUND = re.compile(r"INFO:find_file:[0-9]{1,5} Found ([A-Za-z0-9_-]{1,125}\.bin\.gz)")
MODULE = "/lib/modules/hwtcon_v2.ko waveform_path=/mnt/wfm/waveform_to_use/"


def _events(log):
    last = -1
    for line in log.decode("ascii").splitlines():
        if not INTEREST.search(line):
            continue
        m = STAMP.fullmatch(line)
        if not m:
            raise ValueError
        now = int(m[1]) * 1_000_000 + int(m[2])
        if now <= last:
            raise ValueError
        last = now
        yield m[3]


def _timing(line):
    m = SETTING.fullmatch(line)
    if not m:
        raise ValueError
    delay, length, ext, nm, total = map(int, m.groups())
    if delay + length != total:
        raise ValueError
    return dict(xon_delay=delay, xon_len=length, vgh_ext=ext, vghnm_ext=nm, nightmode_delay=total)


def validate(tree: bytes, log: bytes):
    """A single consistent boot sequence, with no private identifiers in output."""
    if not isinstance(log, bytes) or not 0 < len(log) <= 4 << 20 or b"\0" in log:
        raise ValueError("Expected a bounded AO5 boot log")
    route = panel_power_map.validate(tree)
    try:
        events = _events(log)

        def expect(message):
            if next(events) != message:
                raise ValueError

        for key in ("epd-pmic-en", "epd-en-ts"):
            expect(f"of_get_named_gpiod_flags: parsed '{key}' property of node "
                   f"'{panel_power_map.FITI}[0]' - status (0)")
        expect("fiti 0-003c: fp9937 for display")
        first = _timing(next(events))
        if any(first[k] != route[k] for k in panel_power_map.TIMING):
            raise ValueError
        expect("INFO:mount /dev/mmcblk0p2 to /mnt/wfm OK")
        found = FOUND.fullmatch(next(events))
        if not found:
            raise ValueError
        expect("INFO:find 1 waveform files")
        expect("INFO:Loading: " + MODULE + found[1])
        expect("[HWTCON ERR]enter hwtcon probe @hwtcon_probe,1633")
        expect("[HWTCON ERR]hwtcon parse dts for sw_hgd failed,use default 0(EVT) @hwtcon_epd_init_device_info,133")
        second = _timing(next(events))
        if second != dict(first, xon_len=2500, nightmode_delay=3000):
            raise ValueError
        # The printed size is on the module-loaded line. Do not infer
        # the waveform length, checksum, panel match or calibration from it.
        if (not re.fullmatch(re.escape("INFO:Loaded module " + MODULE + found[1]) + r" \([1-9][0-9]{0,8} bytes\)",
                             next(events)) or next(events, None) is not None):
            raise ValueError
    except (ValueError, StopIteration):
        raise ValueError("Inconsistent AO5 display power evidence") from None
    return dict(evidence="matched", hardware_ready=False, review_required=True, route=route,
                before_probe=first, during_probe=second, sw_hgd_defaulted=True, timing_changed=True,
                waveform_partition=2, selected_path_consistent=True, waveform_bytes_checked=0,
                power_good_verified=False, power_off_verified=False, temperature_verified=False,
                driver_match_verified=False, physical_output_allowed=False)


def _saved(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) != info.st_size:
        raise ValueError
    return data


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    folder = Path(__file__).resolve().parents[2] / "pw7-diagnostics"
    try:
        report = validate(_saved(folder / "live/hardware.dtb", 512 << 10),
                          _saved(folder / "dmesg.txt", 4 << 20))
    except (OSError, ValueError):
        print(json.dumps(dict(evidence="unverified", hardware_ready=False, physical_output_allowed=False)))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
