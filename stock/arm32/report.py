"""Validate the InkLab stock test receipt locally, without any device access."""
import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "target/stock-arm32"
sys.path.insert(0, str(ROOT))
from qemu import book_image


def geometry(rows):
    """Linux block start and size values count 512-byte sectors."""
    totals = [int(m[1]) for line in rows if (m := re.fullmatch(r"/sys/block/mmcblk0/size (\d+)", line))]
    if len(totals) > 1 or totals == [0]:
        raise ValueError("Invalid capacity")
    partitions = {}
    for line in rows:
        if not line.startswith("partition "):
            continue
        match = re.fullmatch(r"partition mmcblk0p(\d+) (\d+) (\d+)", line)
        if not match:
            raise ValueError("Invalid partition report")
        n, first, length = map(int, match.groups())
        if not n or n in partitions or not length or (totals and first + length > totals[0]):
            raise ValueError("Invalid partition bounds")
        partitions[n] = first, length
    previous = 0
    for start, length in sorted(partitions.values()):
        if start < previous:
            raise ValueError("Overlapping physical partitions")
        previous = start + length
    return totals[0] if totals else None, partitions


def overlaps(partitions):
    """Count intersections in bytes. This only compares layouts in memory."""
    b = book_image
    bounds = {"book volume": (b.START * b.SECTOR, b.VOLUME * b.SECTOR),
              "boot container": (b.BOOT * b.SECTOR, b.MAX_FIT)}
    result = {}
    for region, (base, size) in bounds.items():
        hits = {}
        for n, (first, count) in sorted(partitions.items()):
            common = min(base + size, (first + count) * 512) - max(base, first * 512)
            if common > 0:
                hits[n] = common
        result[region] = hits
    return result


def summarize(report, reference):
    rows = report.splitlines()
    if not rows or rows[0] != "InkLab stock test 1" or rows[-1] != "END InkLab":
        raise ValueError("Wrong or truncated stock report")
    summary = []
    for name in ("KEXEC", "KEXEC_FILE", "KEXEC_CORE", "ARM_LPAE"):
        key = "CONFIG_" + name
        enabled = key + "=y" in rows
        disabled = "# " + key + " is not set" in rows
        if enabled and disabled:
            raise ValueError("Conflicting kernel configuration flags")
        summary.append(key + " " + ("enabled" if enabled else "disabled" if disabled else "unknown"))
    flags = [line for line in rows if re.fullmatch(r"/sys/kernel/kexec_loaded [01]", line)]
    if flags:
        summary.append("Kernel reports a replacement image " +
                       ("loaded" if flags[0].endswith("1") else "not loaded"))
    summary.append("Configuration and load status cannot establish boot permission or recovery.")
    total, partitions = geometry(rows)
    if set(partitions) != set(range(1, 11)) or not total:
        summary.append("Storage inventory incomplete or different from the captured ten partitions.")
    if total:
        summary.append(f"eMMC user area {total * 512:,} bytes")
        excess = book_image.SECTORS * book_image.SECTOR - total * 512
        if excess > 0:
            summary.append(f"QEMU card exceeds physical capacity by {excess:,} bytes.")
    for n, (_, length) in sorted(partitions.items()):
        note = " (waveform mount in saved log)" if n == 2 else ""
        summary.append(f"p{n}  {length * 512:,} bytes{note}")
    for region, hits in overlaps(partitions).items():
        if hits:
            summary.append(f"QEMU {region} overlaps " + ", ".join(f"p{n}" for n in hits))
    actual = [line for line in rows if line.startswith("PAGE ")]
    expected = [line for line in reference.splitlines() if line.startswith("PAGE ")]
    if len(expected) != 8:
        raise ValueError("Build the reference Linux test first")
    if actual == expected and "PASS pages=8 size=1272x1696" in rows:
        summary.append("Eight sampled page signatures match the reference.")
    else:
        summary.append("Page signatures incomplete or inconsistent.")
    if "Reader exit 126" in rows and any("Permission denied" in line for line in rows):
        summary.append("Linux denied reader execution (exit 126). No render verified.")
    elif "Reader exit 0" not in rows or "DONE stock" not in rows:
        summary.append("Reader did not finish successfully.")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, default=BUILD / "session")
    args = parser.parse_args()
    print(*summarize((args.folder / "report.txt").read_text(), (BUILD / "linux.log").read_text()), sep="\n")
    page = args.folder / "page.png"
    if page.is_file():
        if page.read_bytes() != (BUILD / "page-1.png").read_bytes():
            raise SystemExit("Physical test PNG differs from the native reference")
        print("First page PNG matches byte for byte. Panel refresh requires visual confirmation.")
