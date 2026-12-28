"""Compare local FIT, optional live DTB, and guest ELF. This never writes a device."""
import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile


def get(file, node, prop, fmt="s"):
    return subprocess.check_output(["fdtget", "-t", fmt, file, node, prop], text=True).strip()


def cells(file, node, prop="reg"):
    return [int(v, 16) for v in get(file, node, prop, "x").split()]


def reservations(data):
    """Decode the FDT header reservation map separately from reg properties."""
    if len(data) < 40:
        raise ValueError("Truncated DTB header")
    magic, total, structure, strings, start, version, _, _, names, tokens = struct.unpack_from(">10I", data)
    if (magic != 0xd00dfeed or total != len(data) or version != 17
            or not 40 <= start < structure or start % 8 or structure % 4
            or structure + tokens > strings or strings + names > total):
        raise ValueError("Malformed FDT layout")
    for offset in range(start, structure - 15, 16):
        base, size = struct.unpack_from(">QQ", data, offset)
        if base == size == 0:
            return
        if not size or base + size >= 1 << 64:
            raise ValueError("Invalid FDT reservation")
        yield base, size
    raise ValueError("FDT reservation map has no terminator")


def check_region(base, size, name):
    if (base < 0x41400000 and base + size > 0x40000000 or
            base < 0x41e00000 and base + size > 0x41800000 or
            base < 0x44080000 and base + size > 0x44000000):
        raise ValueError(f"Reserved region {name} overlaps guest RAM or the DTB window")


def inspect(tree):
    print(get(tree, "/", "model"))
    expected = [
        ("/memory@40000000", "reg", [0, 0x40000000, 0, 0x40000000]),
        ("/interrupt-controller@0c000000", "reg", [0, 0xc000000, 0, 0x40000, 0, 0xc080000, 0, 0x200000]),
        ("/serial@11002000", "reg", [0, 0x11002000, 0, 0x1000]),
        ("/hwtcon_v2@14000000", "reg", [0, 0x14000000, 0, 0x10000, 0, 0x15000000, 0, 0x10000]),
        ("/serial@11002000", "interrupts", [0, 24, 8]),
        ("/mmc@11230000", "reg", [0, 0x11230000, 0, 0x1000, 0, 0x11cd0000, 0, 0x1000]),
        ("/mmc@11230000", "interrupts", [0, 20, 8]),
        ("/mmc@11230000", "bus-width", [8]),
        ("/timer", "clock-frequency", [13000000]),
        ("/hwtcon_v2@14000000/epd", "panel_width", [1272]),
        ("/hwtcon_v2@14000000/epd", "panel_height", [1696]),
    ]
    for node, prop, expected_value in expected:
        actual = cells(tree, node, prop)
        if actual != expected_value:
            raise ValueError(f"{node} {prop}: {actual} differs from {expected_value}")
    for i in range(2):
        if get(tree, f"/cpus/cpu@{i}", "compatible") != "arm,cortex-a53":
            raise ValueError("Unexpected CPU type")
    if get(tree, "/psci", "method") != "smc":
        raise ValueError("Unexpected PSCI conduit")
    raw = tree.read_bytes()
    self_reserved = False
    for base, size in reservations(raw):
        print(f"Header reservation [{base:#x}, {base + size:#x})")
        if base == 0x44000000 and size <= 0x80000 and not self_reserved:
            self_reserved = True
            if size < len(raw):
                print(f"DTB exceeds its reservation by {len(raw) - size} bytes. QEMU protects 512 KiB.")
        else:
            check_region(base, size, "FDT header")
    reserved = subprocess.check_output(["fdtget", "-l", tree, "/reserved-memory"], text=True)
    for name in reserved.splitlines():
        reg = cells(tree, f"/reserved-memory/{name}")
        for high, low, shi, slo in zip(*[iter(reg)] * 4, strict=True):
            base, size = (high << 32) | low, (shi << 32) | slo
            check_region(base, size, name)
    print("AO5 profile values match. No static reservation overlaps the first 20 MiB.")


def inspect_elf(elf, *, ranges=None):
    if len(elf) < 64 or elf[:4] != b"\x7fELF" or elf[5] != 1:
        raise ValueError("Expected a little-endian ELF image")
    machine, = struct.unpack_from("<H", elf, 18)
    if (elf[4], machine) == (1, 40):
        arch, header, fields, pos = "arm", "<II", "<8I", 42
    elif (elf[4], machine) == (2, 183):
        arch, header, fields, pos = "arm64", "<QQ", "<II6Q", 54
    else:
        raise ValueError("Expected ARM or AArch64 ELF")
    start, phoff = struct.unpack_from(header, elf, 24)
    stride, count = struct.unpack_from("<HH", elf, pos)
    if stride != struct.calcsize(fields) or phoff + stride * count > len(elf):
        raise ValueError("Invalid program header table")
    executable = False
    minimum = 0x40008000 if arch == "arm" else 0x40000000
    limit = 0x402fffc0 if arch == "arm" else 0x40300000
    for i in range(count):
        row = struct.unpack_from(fields, elf, phoff + stride*i)
        if row[0] != 1:
            continue
        if arch == "arm":
            _, offset, va, pa, size, mem, flags, _ = row
        else:
            _, flags, offset, va, pa, size, mem, _ = row
        if va != pa or not minimum <= pa <= pa + mem <= limit or size > mem or offset + size > len(elf):
            raise ValueError("ELF segment outside guest image window or truncated")
        if ranges is not None and mem:
            ranges.append((pa, pa + mem, f"ELF PT_LOAD {i}"))
        executable |= bool(flags & 1 and pa <= start < pa + size)
    if not executable:
        raise ValueError("Entry outside executable image")
    return arch, start


def live_collisions(iomem, ranges):
    """Intersect physical intervals with the unmasked live Linux resource map."""
    owners = []
    for row in iomem.splitlines():
        match = re.fullmatch(r"\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*(Kernel code|Kernel data)\s*", row)
        if match:
            first, last = (int(field, 16) for field in match.groups()[:2])
            if not first or last < first:
                raise ValueError("Masked or invalid kernel address range in iomem")
            owners.append((first, last + 1, match[3]))
    if {owner for _, _, owner in owners} != {"Kernel code", "Kernel data"}:
        raise ValueError("Incomplete Linux resource map")
    return [(max(start, lo), min(end, hi), name, owner)
            for start, end, name in ranges for lo, hi, owner in owners
            if max(start, lo) < min(end, hi)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", type=Path, default=Path("target/firmware/extracted/boot_images/boot.img"))
    parser.add_argument("--live", type=Path)
    parser.add_argument("--iomem", type=Path, help="saved, unmasked Linux resource map")
    parser.add_argument("--reader", action="store_true", help="include Zero ARM32 reader runtime memory")
    parser.add_argument("--elf", type=Path, default=Path("target/armv7a-none-eabi/release/micro"))
    args = parser.parse_args()
    if args.reader and not args.iomem:
        parser.error("--reader requires --iomem")
    conf = "/configurations/" + get(args.fit, "/configurations", "default")
    kernel = "/images/" + get(args.fit, conf, "kernel")
    dt = "/images/" + get(args.fit, conf, "fdt")
    arch = get(args.fit, kernel, "arch")
    entry, = cells(args.fit, kernel, "entry")
    print(f"Stock {conf}: {arch} entry {entry:#x}")
    with tempfile.TemporaryDirectory() as d:
        tree = Path(d) / "stock.dtb"
        tree.write_bytes(bytes(cells(args.fit, dt, "data")))
        inspect(tree)
    if args.live:
        inspect(args.live)
    else:
        print("Live device tree missing. Stock defaults may change at boot.")
    ranges = []
    guest_arch, start = inspect_elf(args.elf.read_bytes(), ranges=ranges)
    if args.iomem:
        if args.reader:
            if guest_arch != "arm":
                parser.error("--reader requires the ARM32 reader")
            ranges.extend([(0x402fffc0, 0x40300000, "kernel fault record"),
                           (0x40300000, 0x41000000, "reader stacks and frames"),
                           (0x41000000, 0x41000000 + 1272 * 1696, "reader display staging")])
        for lo, hi, role, owner in live_collisions(args.iomem.read_text(), ranges):
            print(f"CONFLICT {role} overlaps {owner} at [{lo:#x}, {hi:#x}) by {hi-lo:,} bytes")
        print("Unlisted memory is not necessarily free. Never load this ELF into running Linux.")
    print(f"Guest ELF: {guest_arch} entry {start:#x}")
    if (arch, entry) != (guest_arch, start):
        print("MISMATCH: guest architecture or entry differs from stock.")
    else:
        print("MATCH: stock architecture and entry address only. QEMU supplies the boot environment.")
    print("FLASH NO-GO: partial display model, no proven native handoff or independent restore.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
