"""Check the Zero RAM shelf against the captured AO5 DTB and QEMU RAM aliases."""
import argparse
import json
from pathlib import Path
import re
import struct

from . import native_image, ram_shelf
from .inspect_ao5 import reservations

SHELF_START, SHELF_SIZE = 0x48000000, ram_shelf.CAPACITY
RETAINED_START, RETAINED_SIZE = 0x49800000, 0x8000
APPEND_START = 0x4a000000
DTB, DTB_LIMIT = 0x44000000, 0x44080000
INITRD = (DTB_LIMIT, 0x44326600)
MAX_RESERVATIONS = 128  # Guest range table, including initrd and excluding the DTB slot.
DRAM = (0x40000000, 0x80000000)
# qemu/hw/arm/amaro.c exposes these aliases of the 1 GiB backing store.
BANKS = ((0x40000000, 0x43000000), (0x43500000, 0x44600000),
         (0x45600000, 0x5F000000), (0x5F400000, 0x80000000))
# Require every known range even if a damaged tree drops an entire node.
STATIC = {
    "atf-reserved-memory@43000000": (0x43000000, 0x43030000),
    "optee-reserved-memory@43030000": (0x43030000, 0x43400000),
    "optee-shared-memory@43400000": (0x43400000, 0x43500000),
    "ram_console-reserved-memory@44400000": (0x44400000, 0x4440C000),
    "atf-aee-reserved-memory": (0x4440C000, 0x44410000),
    "ramoops@44410000": (0x44410000, 0x444F0000),
    "minirdump-reserved-memory@444f0000": (0x444F0000, 0x44500000),
    "kedump_buffer-reserved-memory@44500000": (0x44500000, 0x44600000),
    "pipeline_region": (0x44600000, 0x45600000),
    "consys-reserve-memory": (0x5F000000, 0x5F400000),
}
WORK = (
    (native_image.FAULT_AREA, native_image.STACK, "kernel fault record"),
    (0x40300000, 0x40400000, "kernel stack"),
    (0x40400000, 0x40800000, "reader and hash stacks"),
    (0x40800000, 0x40FFF000, "frame pool and padding"),
    (0x40FFF000, 0x41000000, "exchange page guard"),
    (0x41000000, 0x41400000, "display staging"),
    (0x41800000, 0x41E00000, "driver stacks and buffers"),
)


def _nodes(data, *, offsets=None, max_tokens=None):
    """Parse the v17 structure block without losing duplicate nodes or properties."""
    _, _, start, names, _, _, compat, _, names_len, length = struct.unpack_from(">10I", data)
    if compat != 16 or length % 4 or not length or not names_len:
        raise ValueError("Unsupported DTB blocks")
    tokens = data[start:start+length]
    strings = data[names:names+names_len]
    result, stack, parents = {}, [], set()
    pos = 0
    while pos < len(tokens):
        if max_tokens is not None:
            if max_tokens <= 0:
                raise ValueError("Excessive DTB structure")
            max_tokens -= 1
        tag, = struct.unpack_from(">I", tokens, pos)
        pos += 4
        if tag == 1:
            end = tokens.find(b"\0", pos)
            if end < 0 or len(stack) >= 32:
                raise ValueError("Invalid DTB node name or depth")
            name = tokens[pos:end].decode("ascii")
            pos = (end+4) & ~3
            if not stack:
                if name or result:
                    raise ValueError("Ambiguous DTB root")
                path = ""
            else:
                if not name or "/" in name:
                    raise ValueError("Invalid DTB child name")
                parents.add(stack[-1])
                path = stack[-1] + "/" + name
            if path in result or len(path) > 256:
                raise ValueError("Duplicate or excessive DTB node path")
            result[path] = {}
            stack.append(path)
        elif tag == 2 and stack:
            stack.pop()
        elif tag == 3 and stack and stack[-1] not in parents:
            if pos + 8 > length:
                raise ValueError("Truncated DTB property")
            size, index = struct.unpack_from(">II", tokens, pos)
            pos += 8
            end = strings.find(b"\0", index)
            if end <= index or pos + size > length or (max_tokens is not None and end - index > 256):
                raise ValueError("Invalid DTB property length or name")
            key = strings[index:end].decode("ascii")
            props = result[stack[-1]]
            if key in props:
                raise ValueError("Duplicate DTB property")
            if offsets is not None:
                offsets[stack[-1], key] = start + pos
            props[key] = data[start+pos:start+pos+size]
            pos += (size+3) & ~3
        elif tag == 4:
            continue
        elif tag == 9 and result and not stack and pos == length:
            return result
        else:
            raise ValueError("Malformed DTB structure")
    raise ValueError("Missing DTB end token")


def _within(bounds, start, end):
    return bounds[0] <= start < end <= bounds[1]


def _disjoint(ranges):
    ordered = sorted(ranges)
    for (_, end, name), (start, _, other) in zip(ordered, ordered[1:]):
        if start < end:
            raise ValueError(f"{name} overlaps {other} at {start:#x}")


def _tree(data):
    if not 40 <= len(data) <= DTB_LIMIT - DTB:
        raise ValueError("DTB size outside the AO5 slot")
    header = [(a, a+n) for a, n in reservations(data)]
    if struct.unpack_from(">I", data, 28)[0] != 0:
        raise ValueError("Expected AO5 boot CPU0")
    structure, _, offset = struct.unpack_from(">III", data, 8)
    if any(data[offset + (len(header)+1)*16:structure]):
        raise ValueError("Unexpected data after DTB reservation terminator")
    nodes = _nodes(data)
    for path in ("", "/reserved-memory"):
        props = nodes.get(path, {})
        if any(props.get(k) != struct.pack(">I", 2) for k in ("#address-cells", "#size-cells")):
            raise ValueError("Expected two-cell AO5 addresses and sizes")
    if (nodes["/reserved-memory"].get("ranges") != b""
            or nodes["/reserved-memory"].get("status", b"okay\0") != b"okay\0"):
        raise ValueError("Missing or translated reserved-memory ranges")
    memory = [p for p, props in nodes.items() if props.get("device_type") == b"memory\0"
              or p == "/memory" or p.startswith("/memory@")]
    if memory != ["/memory@40000000"]:
        raise ValueError("Ambiguous or missing AO5 memory node")
    ram = nodes[memory[0]]
    if (ram.get("reg") != struct.pack(">QQ", DRAM[0], DRAM[1]-DRAM[0])
            or ram.get("device_type") != b"memory\0" or "linux,usable-memory" in ram
            or ram.get("status", b"okay\0") != b"okay\0"):
        raise ValueError("Expected the full 1 GiB AO5 memory extent")
    chosen = nodes.get("/chosen", {})
    if (any(p.startswith("/chosen@") for p in nodes)
            or "linux,usable-memory-range" in chosen or INITRD not in header
            or any(chosen.get("linux,initrd-" + key) != struct.pack(">Q", value)
                   for key, value in zip(("start", "end"), INITRD))):
        raise ValueError("Unexpected or missing AO5 initrd or memory restriction")
    reserved = []
    matched = set()
    for path, props in nodes.items():
        if path.startswith("/reserved-memory@"):
            raise ValueError("Ambiguous reserved-memory node")
        if not path.startswith("/reserved-memory/"):
            continue
        key = path[len("/reserved-memory/"):]
        reg = props.get("reg", b"")
        if ("/" in key or not reg or len(reg) % 16
                or {"size", "alloc-ranges", "alignment", "reusable"} & props.keys()
                or props.get("status", b"okay\0") != b"okay\0"):
            raise ValueError("Invalid or dynamic reserved-memory extent")
        for base, length in struct.iter_unpack(">QQ", reg):
            end = base + length
            if key in STATIC:
                if key in matched or STATIC[key] != (base, end):
                    raise ValueError(f"Unexpected AO5 reservation {key}")
                matched.add(key)
            mapped = any(_within(bank, base, end) for bank in BANKS)
            if mapped == ("no-map" in props) or props.get("no-map", b""):
                raise ValueError("Reservation disagrees with QEMU bank mapping")
            reserved.append((base, end, key))
    if matched != STATIC.keys():
        raise ValueError("Incomplete AO5 static reservations")
    self_end = None
    for start, end in header:
        if start == DTB:
            if (self_end is not None or end > DTB_LIMIT or
                    (end < DTB + len(data) and (end - DTB, len(data)) != (0x15000, 0x15080))):
                raise ValueError("Ambiguous or insufficient DTB self-reservation")
            self_end = end
        else:
            reserved.append((start, end, "initrd" if (start, end) == INITRD else "memreserve"))
    if self_end is None:
        raise ValueError("Missing DTB self-reservation")
    if len(reserved) > MAX_RESERVATIONS:
        raise ValueError("Too many AO5 reservations for the guest range table")
    if any(not _within(DRAM, a, b) for a, b, _ in reserved):
        raise ValueError("Reservation outside AO5 DRAM")
    return reserved, self_end


def _row(start, end, name):
    return dict(start=start, end=end, name=name)


def _linux(text, guest):
    banks, kernel, named = [], {}, []
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*(\S.*?)\s*", line)
        if not match:
            raise ValueError("Malformed saved iomem line")
        start, end, name = int(match[1], 16), int(match[2], 16)+1, match[3]
        if not 0 < start < end <= 1 << 64:
            raise ValueError("Masked or invalid iomem interval")
        if name == "System RAM":
            banks.append((start, end))
        elif start < DRAM[1] and end > DRAM[0]:
            if not any(_within(bank, start, end) for bank in BANKS):
                raise ValueError("Unexpected Linux resource across QEMU RAM banks")
            named.append((start, end, name))
            if name in ("Kernel code", "Kernel data"):
                if name in kernel:
                    raise ValueError("Ambiguous Linux kernel range")
                kernel[name] = (start, end)
    if tuple(banks) != BANKS or set(kernel) != {"Kernel code", "Kernel data"}:
        raise ValueError("Incomplete or different AO5 Linux map")
    _disjoint([(a, b, name) for name, (a, b) in kernel.items()])
    conflicts = [dict(start=max(a, lo), end=min(b, hi), guest=role, owner=owner)
                 for a, b, role in guest for owner, (lo, hi) in kernel.items()
                 if max(a, lo) < min(b, hi)]
    overlaps = [_row(max(SHELF_START, a), min(SHELF_START+SHELF_SIZE, b), name)
                for a, b, name in named if a < SHELF_START+SHELF_SIZE and SHELF_START < b]
    return dict(shelf_in_system_ram=True, shelf_named_overlaps=overlaps, kernel_overlaps=conflicts)


def validate(dtb, elf, shelf_size, *, iomem=None, bellatrix=False, power=False, translated=False,
             usb=False, high=False, store=False, cable=False, stock_return=False, boot_watch=False,
             live_watch=False, live_journal=False, live_power=False, read_only=False, lid=False, toprgu=False):
    """Validate a fresh QEMU layout only. Inputs are bytes, byte count and optional saved text."""
    if SHELF_START % (2 << 20) or SHELF_SIZE % (2 << 20):
        raise ValueError("RAM shelf mapping does not align to 2 MiB blocks")
    if (type(shelf_size) is not int or not ram_shelf.HEADER < shelf_size <= SHELF_SIZE
            or (shelf_size - ram_shelf.HEADER) % ram_shelf.PAGE):
        raise ValueError("Expected a shelf header and whole records within the 16 MiB RAM slot")
    reserved, self_end = _tree(bytes(dtb))
    segments = native_image.audit(elf, ram_shelf=True, bellatrix=bellatrix, power=power,
                                  translated=translated, usb=usb, high=high, store=store, cable=cable,
                                  stock_return=stock_return, boot_watch=boot_watch, live_watch=live_watch,
                                  live_journal=live_journal, live_power=live_power, read_only=read_only, lid=lid, toprgu=toprgu)["segments"]
    if lid:
        from . import lid_map
        lid_map.validate(dtb)
    if power:
        from . import pmic_map
        pmic = pmic_map.validate(dtb)
    shift = native_image.HIGH_OFFSET if high else 0
    work = [(a + shift, b + shift, name) for a, b, name in WORK]
    if usb:
        from . import usb_map
        usb_map.validate(dtb)
        work.append((0x42000000, 0x42010000, "USB DMA buffers"))
        if cable:
            work.append((0x42011000, 0x42012000, "Read-only connector state"))
        work.append((APPEND_START, APPEND_START + SHELF_SIZE, "USB append staging"))
    if bellatrix:
        work.append((0x41400000 + shift, 0x41800000 + shift, "MDP output and padding"))
        if high:
            # Preserve the high RAM contract that the final row ends at
            # the top of the driver stacks, above the MDP output slot.
            work.sort()
    shelf = (SHELF_START, SHELF_START+SHELF_SIZE, "RAM shelf")
    slot = (DTB, DTB_LIMIT, "DTB window")
    image = [(s["start"], s["end"], "PT_LOAD " + str(s["index"])) for s in segments]
    guest = [*image, *work, shelf, slot]
    if high:
        retained = (RETAINED_START, RETAINED_START + RETAINED_SIZE, "retained journal")
        guest.append(retained)
    if not all(_within(DRAM, a, b) and any(_within(bank, a, b) for bank in BANKS) for a, b, _ in guest):
        raise ValueError("Guest extent crosses an unmapped QEMU RAM boundary")
    # Guard linker gaps, including the unused space below the entry point.
    kernel = (DRAM[0] + shift, native_image.FAULT_AREA + shift, "kernel window")
    _disjoint(guest)
    if high:
        # The high reader reserves its entire 30 MiB window, including the
        # MDP output slot even on builds that leave it empty. Require the
        # same strict, hierarchical saved map as the returning startup check.
        from . import return_map
        _disjoint([kernel, *work])
        high_end = max(end for _, end, _ in work)
        windows = [(kernel[0], high_end, "high reader"), slot, shelf, retained]
        for start, end, _ in windows:
            return_map._linux(iomem, start, end)
    else:
        windows = [kernel, *work, slot, shelf]
    _disjoint([*reserved, *windows])
    planes = (0x44D00000, 0x44D00000 + (2 if bellatrix else 4)*1272*1696)
    if not _within(STATIC["pipeline_region"], *planes):
        raise ValueError("Modeled HWTCON work planes exceed the pipeline reservation")
    report = dict(
        shelf=dict(start=SHELF_START, end=shelf[1], size=SHELF_SIZE,
                   loaded_end=SHELF_START+shelf_size, loaded_size=shelf_size),
        dtb=dict(start=DTB, end=DTB+len(dtb), window_end=DTB_LIMIT,
                 reservation_end=self_end, shortfall=max(0, DTB+len(dtb)-self_end)),
        memory=dict(start=DRAM[0], end=DRAM[1]),
        banks=[dict(start=a, end=b) for a, b in BANKS], segments=segments,
        work=[_row(*r) for r in work], reservations=[_row(*r) for r in sorted(reserved)],
        hwtcon_private=dict(start=planes[0], end=planes[1]),
        stock_linux=None if iomem is None else _linux(iomem, guest), hardware_ready=False)
    if high:
        report["retained"] = dict(start=retained[0], end=retained[1], size=RETAINED_SIZE)
    if toprgu:
        start = native_image.RGU_SLOT
        if (start != 0x46000200 or native_image.RGU_BASE != 0x10007000
                or not _within((kernel[0]+20, segments[0]["start"]), start, start+32)):
            raise ValueError("Unexpected simulator watchdog grant placement")
        report["toprgu"] = dict(start=start, end=start+32, privileged_page=native_image.RGU_BASE)
    if live_watch:
        # high_map.rs assigns only the first 2 MiB of this combined
        # reservation to the reader. The hash task owns the second block.
        pulse = native_image.LIVE_WATCH_ADDRESS
        reader = (0x46400000, 0x46600000)
        if (not _within(reader, pulse - 32, pulse + 16)
                or not any(_within((a, b), *reader) for a, b, _ in work)):
            raise ValueError("Simulator watch mailboxes outside private reader RAM")
        report["live_watch"] = dict(boot_start=pulse - 32, heartbeat_start=pulse, end=pulse + 16)
    if live_power:
        # INPUT owns the third private page. The first page is cleared on
        # driver restart and the second is reserved for touch transfers.
        page = 0x41a02000 + shift
        tx, rx, owner = native_image.LIVE_POWER_ADDRESSES
        if ((tx, rx, owner) != (page, page + 0x40, page + 0x80)
                or not any(name == "driver stacks and buffers" and _within((a, b), page, page + 4096)
                           for a, b, name in work)):
            raise ValueError("Unexpected PMIC DMA layout in the relocated input service")
        report["live_power"] = dict(tx=tx, rx=rx, owner=owner, page_start=page,
                                    page_end=page + 4096, pmic=pmic)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", required=True, type=Path)
    parser.add_argument("--elf", required=True, type=Path)
    parser.add_argument("--shelf-size", required=True, type=int, help="Actual shelf byte count")
    parser.add_argument("--iomem", type=Path, help="Saved AO5 /proc/iomem text")
    parser.add_argument("--bellatrix-cable", action="store_true", help="Require local boot with opt-in USB")
    parser.add_argument("--bellatrix-usb", action="store_true", help="Check the virtual USB import profile")
    parser.add_argument("--bellatrix-power", action="store_true", help="Check the virtual PMIC profile and bus")
    parser.add_argument("--bellatrix", action="store_true", help="Include the RAM reader MDP DMA surface")
    parser.add_argument("--sim-toprgu", action="store_true", help="Require the inherited simulator timer profile")
    parser.add_argument("--sim-lid", action="store_true", help="Require the isolated Hall input reader")
    parser.add_argument("--sim-read-only", action="store_true", help="Require a diskless snapshot build")
    parser.add_argument("--sim-journal", action="store_true", help="Check the simulated journal build")
    parser.add_argument("--sim-stock-return", action="store_true", help="Check the Bellatrix guest reset build")
    parser.add_argument("--sim-boot-watch", action="store_true", help="Check the simulated boot watch build")
    parser.add_argument("--sim-live-power", action="store_true", help="Require monitored journal and PMIC telemetry")
    parser.add_argument("--sim-live-journal", action="store_true", help="Require the monitored Bellatrix journal reader")
    parser.add_argument("--sim-live-watch", action="store_true", help="Check the simulated reader heartbeat build")
    parser.add_argument("--high-ram", action="store_true", help="Require the relocated reader and saved --iomem")
    parser.add_argument("--translated-dma", action="store_true", help="Check the translated amaro32 display profile")
    args = parser.parse_args()
    if args.sim_lid:
        args.high_ram = args.bellatrix = True
    if args.sim_read_only:
        args.high_ram = True
    if args.sim_toprgu:
        args.sim_stock_return = True
    if args.sim_live_power:
        args.sim_live_journal = args.bellatrix_power = True
    if args.sim_live_journal:
        args.sim_live_watch = args.sim_journal = True
    if args.sim_live_watch:
        args.sim_boot_watch = True
    if args.sim_boot_watch:
        args.sim_stock_return = True
    if args.sim_stock_return:
        args.high_ram = args.bellatrix = True
    if args.bellatrix_cable:
        args.bellatrix_usb = args.bellatrix_power = True
    if (args.high_ram or args.sim_journal) and args.iomem is None:
        parser.error("--sim-journal requires --iomem" if args.sim_journal else "--high-ram requires --iomem")
    try:
        for path, limit in [(args.dtb, DTB_LIMIT-DTB), (args.elf, native_image.MAX_BYTES),
                            (args.iomem, 1 << 20)]:
            if path is not None and (path.is_symlink() or not path.is_file()
                                     or not 0 < path.stat().st_size <= limit):
                raise ValueError("Expected a bounded, regular saved input file")
        result = validate(args.dtb.read_bytes(), args.elf.read_bytes(), args.shelf_size,
                          iomem=args.iomem.read_text() if args.iomem else None,
                          bellatrix=args.bellatrix or args.bellatrix_power or args.bellatrix_usb,
                          power=args.bellatrix_power, usb=args.bellatrix_usb, cable=args.bellatrix_cable,
                          translated=args.translated_dma, high=args.high_ram or args.sim_journal,
                          store=args.sim_journal, read_only=args.sim_read_only, lid=args.sim_lid, stock_return=args.sim_stock_return,
                          boot_watch=args.sim_boot_watch, live_watch=args.sim_live_watch,
                          live_journal=args.sim_live_journal, live_power=args.sim_live_power, toprgu=args.sim_toprgu)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
