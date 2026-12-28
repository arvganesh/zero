"""Audit the stripped Zero ARM32 reading-room ELF offline.

Checks build identity and the kernel.ld memory contract. A match says nothing
about authenticity, hardware handoff, peripheral readiness or recoverability.
Only local regular files are accepted. Nothing is executed or packaged.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys

ENTRY, DATA, STACK = 0x40008000, 0x40200000, 0x40300000
FAULT_AREA = STACK - 64
HIGH_OFFSET = 0x06000000
MAX_BYTES = 4 * 1024 * 1024
ELF = struct.Struct("<16sHH5I6H")
PH = struct.Struct("<8I")
SH = struct.Struct("<10I")
PT_LOAD, GNU_STACK, GNU_RELRO, ARM_EXIDX = 1, 0x6474E551, 0x6474E552, 0x70000001
PERMISSIONS = {5: "RX", 4: "R", 6: "RW"}
MARKER = b"ZERO-AO5-V1:"
TRANSLATED = b"ZERO-DMA-IOVA"
HIGH_MARKER = b"ZERO-HIGH-RAM"
LID_MARKER = b"ZERO-SIM-LID"
LID_INPUT = b"hall_int_n"
SNAPSHOT_MARKER = b"ZERO-SIM-VIEW-01"
SNAPSHOT_REPORT = b"JOURNAL read-only snapshot"
MDP_MARKER = b"ZERO-MDP-Y8"
STORE_MARKER = b"ZERO-SIM-NVM"
STORE_CONFIRMATION = b"JOURNAL durable book="
RETURN_MARKER = b"ZERO-SIM-RETURN"
RETURN_CONFIRMATION = b"RETURN confirmed"
RGU_MARKER = b"ZERO-SIM-TOPRGU"
RGU_SLOT = 0x46000200
RGU_BASE = 0x10007000
RGU_WORDS = struct.pack("<4I", RGU_SLOT, RGU_SLOT ^ 0xFFFFFFFF, RGU_BASE, RGU_BASE ^ 0xFFFFFFFF)
BOOT_WATCH_MARKER = b"ZERO-SIM-BOOT-WATCH"
# The simulated acknowledgement also retains the request and ready words
# with their complements. Erasing a feature tag cannot remove this evidence.
BOOT_WATCH_WORDS = struct.pack("<4I", 0x5152455A, 0xAEADBAA5, 0x5944525A, 0xA6BBADA5)
LIVE_WATCH_MARKER = b"ZLIVv1!!"
LIVE_JOURNAL_MARKER = b"ZJRNv1!!"
LIVE_POWER_MARKER = b"ZPWRv1!!"
POWER_REPORT = b"PMIC external="
LIVE_POWER_ADDRESSES = (0x47A02000, 0x47A02040, 0x47A02080)
LIVE_POWER_WORDS = struct.pack("<6I", *(x for address in LIVE_POWER_ADDRESSES
                                        for x in (address, address ^ 0xFFFFFFFF)))
LIVE_JOURNAL_MESSAGE = b"Only confirmed saves survive a restart."
LIVE_JOURNAL_WARNING = b"Unsaved changes will be lost on restart."
LIVE_WATCH_ADDRESS = 0x46400220
LIVE_WATCH_WORDS = struct.pack("<2I", LIVE_WATCH_ADDRESS, LIVE_WATCH_ADDRESS ^ 0xFFFFFFFF)
FEATURES = ("amaro", "amaro-reader", "amaro-book", "reading-room",
            "ko-service", "kernel-check", "bellatrix-mdp", "ram-shelf")
EXPECTED = 0x0F
RAM_EXPECTED = EXPECTED | 0x80


def _identity(data, rodata, ram_shelf, bellatrix, power=False, translated=False, usb=False,
              high=False, store=False, cable=False, stock_return=False, boot_watch=False,
              live_watch=False, live_journal=False, live_power=False, read_only=False, lid=False, toprgu=False):
    required = "ram-shelf" if ram_shelf else "reading-room"
    if bellatrix:
        if not ram_shelf:
            raise ValueError("Bellatrix display audit requires the RAM shelf")
        required += ",bellatrix-mdp"
    if power:
        if not bellatrix:
            raise ValueError("Power telemetry requires the Bellatrix RAM reader")
        required = "bellatrix-power"
    if usb:
        if not bellatrix:
            raise ValueError("USB import requires a Bellatrix RAM reader")
        required = "bellatrix-reader" if power else "bellatrix-usb"
    if type(cable) is not bool or (cable and not (power and usb)):
        raise ValueError("Cable mode requires both USB and power telemetry")
    if cable:
        required = "bellatrix-cable"
    if translated:
        if not ram_shelf or bellatrix:
            raise ValueError("Translated DMA requires the amaro32 RAM reader")
        required = "amaro-iova"
    if high:
        required = "high-ram,bellatrix-mdp" if bellatrix else "sim-journal" if store else "high-ram"
    if stock_return:
        required = "sim-boot-watch" if boot_watch else "sim-stock-return"
    if live_watch:
        required = "sim-live-journal" if live_journal else "sim-live-watch"
    if live_power:
        required = "sim-live-power"
    if read_only:
        required = "sim-read-only"
    if lid:
        required = "sim-lid"
    if toprgu:
        required = "sim-toprgu"
    rebuild = f"Rebuild micro with --target armv7a-none-eabi --release --features {required} only."
    # The marker survives release stripping. Check the actual loaded constant
    # pool, and independently check for reader and external service paths.
    if b"KO opening book=" in rodata or b"ZEROKO1" in rodata:
        raise ValueError("KOReader service image (ko-service) requires a companion. " + rebuild)
    pos = rodata.find(MARKER)
    if pos < 0 or pos + len(MARKER) >= len(rodata) or data.count(MARKER) != 1:
        raise ValueError("Missing, ambiguous or misplaced Zero build marker in .rodata. " + rebuild)
    mask = rodata[pos + len(MARKER)]
    names = [name for i, name in enumerate(FEATURES) if mask & (1 << i)]
    expected = RAM_EXPECTED if ram_shelf else EXPECTED
    if mask != expected | (0x40 if bellatrix else 0):
        profile = "benchmark" if mask == 1 else ", ".join(names) or "unknown"
        raise ValueError(f"Wrong build profile ({profile}, mask {mask:#04x}). {rebuild}")
    if b"ROOM Library books=" not in rodata or b"INKVIEW1" not in rodata:
        raise ValueError("Missing native library and checkpoint evidence. " + rebuild)
    has_ram = b"PASS RAM shelf records=" in rodata
    if has_ram != ram_shelf:
        raise ValueError("RAM shelf evidence does not match the build profile. " + rebuild)
    if (MDP_MARKER in rodata) != bellatrix:
        raise ValueError("MDP display evidence does not match the build profile. " + rebuild)
    if data.count(b"ZERO-PMIC-RO") != int(power) or rodata.count(b"ZERO-PMIC-RO") != int(power):
        raise ValueError("Power telemetry evidence does not match the build profile. " + rebuild)
    if b"ZERO-GPT-RO" in data:
        raise ValueError("The GPT inspection build is not a reading room. " + rebuild)
    if data.count(b"ZERO-USB-ECM") != int(usb) or rodata.count(b"ZERO-USB-ECM") != int(usb):
        raise ValueError("USB import marker does not match the build profile. " + rebuild)
    if data.count(b"ZERO-CABLE-RO") != int(cable) or rodata.count(b"ZERO-CABLE-RO") != int(cable):
        raise ValueError("Cable policy marker does not match the build profile. " + rebuild)
    if cable:
        names.append("bellatrix-cable")
    if usb:
        names.append("bellatrix-usb")
    if power:
        names.append("bellatrix-power")
    if (data.count(TRANSLATED) != int(translated)
            or rodata.startswith(TRANSLATED, pos + len(MARKER) + 1) != translated):
        raise ValueError("Translated DMA marker does not match the requested reader. " + rebuild)
    if translated:
        names.append("amaro-iova")
    if (data.count(HIGH_MARKER) != int(high)
            or rodata.startswith(HIGH_MARKER, pos + len(MARKER) + 1) != high):
        raise ValueError("High RAM marker does not match the requested reader. " + rebuild)
    if high:
        names.append("high-ram")
    pos += len(MARKER) + 1 + len(HIGH_MARKER)
    if (data.count(STORE_MARKER) != int(store) or rodata.startswith(STORE_MARKER, pos) != store
            or (STORE_CONFIRMATION in rodata) != store):
        raise ValueError("Simulator journal marker does not match the requested reader. " + rebuild)
    if store:
        pos += len(STORE_MARKER)
    if (data.count(SNAPSHOT_MARKER) != int(read_only) or rodata.count(SNAPSHOT_MARKER) != int(read_only)
            or (SNAPSHOT_REPORT in rodata) != read_only):
        raise ValueError("Read-only snapshot evidence does not match the requested reader. " + rebuild)
    if read_only:
        names.append("sim-read-only")
    if high and bellatrix and (data.count(MDP_MARKER) != 1 or not rodata.startswith(MDP_MARKER, pos)):
        raise ValueError("Expected the MDP marker immediately after the high RAM and optional journal markers. " + rebuild)
    if (data.count(LID_MARKER) != int(lid) or rodata.count(LID_MARKER) != int(lid)
            or (LID_INPUT in rodata) != lid
            or (lid and not rodata.startswith(LID_MARKER, pos + len(MDP_MARKER)))):
        raise ValueError("Lid input profile does not match the reader. " + rebuild)
    if lid:
        names.append("sim-lid")
    if (data.count(RETURN_MARKER) != int(stock_return)
            or rodata.count(RETURN_MARKER) != int(stock_return)
            or rodata.startswith(RETURN_MARKER, pos + len(MDP_MARKER)) != stock_return):
        raise ValueError("Simulator stock return marker does not match the requested reader. " + rebuild)
    # An erased marker alone must not make the reset build appear ordinary.
    if (RETURN_CONFIRMATION in data) != stock_return or (RETURN_CONFIRMATION in rodata) != stock_return:
        raise ValueError("Stock return confirmation does not match the requested reader. " + rebuild)
    if stock_return:
        names.append("sim-stock-return")
    if (data.count(RGU_MARKER) != int(toprgu)
            or rodata.startswith(RGU_MARKER, pos + len(MDP_MARKER) + len(RETURN_MARKER)) != toprgu
            or data.count(RGU_WORDS) != int(toprgu) or rodata.count(RGU_WORDS) != int(toprgu)):
        raise ValueError("Simulator TOPRGU evidence mismatch. " + rebuild)
    if toprgu:
        names.append("sim-toprgu")
    if (data.count(BOOT_WATCH_MARKER) != int(boot_watch)
            or rodata.count(BOOT_WATCH_MARKER) != int(boot_watch)
            or rodata.startswith(BOOT_WATCH_MARKER, pos + len(MDP_MARKER) + len(RETURN_MARKER)) != boot_watch):
        raise ValueError("Simulator boot watch marker does not match the requested reader. " + rebuild)
    if data.count(BOOT_WATCH_WORDS) != int(boot_watch) or rodata.count(BOOT_WATCH_WORDS) != int(boot_watch):
        raise ValueError("Simulator boot watch words do not match the requested reader. " + rebuild)
    if boot_watch:
        names.append("sim-boot-watch")
    live_pos = pos + len(MDP_MARKER) + len(RETURN_MARKER) + len(BOOT_WATCH_MARKER)
    if (data.count(LIVE_WATCH_MARKER) != int(live_watch)
            or rodata.count(LIVE_WATCH_MARKER) != int(live_watch)
            or rodata.startswith(LIVE_WATCH_MARKER, live_pos) != live_watch):
        raise ValueError("Simulator live watch marker does not match the requested reader. " + rebuild)
    if data.count(LIVE_WATCH_WORDS) != int(live_watch) or rodata.count(LIVE_WATCH_WORDS) != int(live_watch):
        raise ValueError("Simulator live watch address does not match the requested reader. " + rebuild)
    if live_watch:
        names.append("sim-live-watch")
    if store:
        names.append("sim-journal")
    # This combination authorizes synthetic storage only in the monitored build.
    # Require a separate tag and independent evidence of the different dialog.
    if (data.count(LIVE_JOURNAL_MARKER) != int(live_journal)
            or rodata.startswith(LIVE_JOURNAL_MARKER, live_pos + len(LIVE_WATCH_MARKER)) != live_journal
            or any((text in section) != live_journal
                   for text in (LIVE_JOURNAL_MESSAGE, LIVE_JOURNAL_WARNING) for section in (data, rodata))):
        raise ValueError("Simulator live journal evidence does not match the requested reader. " + rebuild)
    if live_journal:
        names.append("sim-live-journal")
    # Both tags are emitted together in the loaded build descriptor. The
    # independent address evidence is emitted by the PMIC service itself.
    power_pos = live_pos + len(LIVE_WATCH_MARKER) + len(LIVE_JOURNAL_MARKER)
    if (data.count(LIVE_POWER_MARKER) != int(live_power)
            or rodata.startswith(LIVE_POWER_MARKER + b"ZERO-PMIC-RO", power_pos) != live_power
            or data.count(LIVE_POWER_WORDS) != int(live_power)
            or rodata.count(LIVE_POWER_WORDS) != int(live_power)
            or high and ((POWER_REPORT in data) != live_power or (POWER_REPORT in rodata) != live_power)):
        raise ValueError("Simulator live power evidence does not match the requested reader. " + rebuild)
    if live_power:
        names.append("sim-live-power")
    return names, mask


def _loads(data, phoff, count, shoff, shift):
    loads = []
    previous_end, previous_file = ENTRY + shift, phoff + count * PH.size
    for i in range(count):
        kind, offset, va, pa, size, memory, flags, align = PH.unpack_from(data, phoff + i * PH.size)
        if kind == GNU_STACK:
            if flags != 6 or memory or size:
                raise ValueError("Invalid or executable GNU stack")
            continue
        if kind in (GNU_RELRO, ARM_EXIDX):
            # These auxiliary headers describe subsets of other mappings.
            if flags != 4 or va != pa or not 0 < size <= memory or not any(
                    s["start"] <= pa and pa + memory <= s["end"]
                    and offset - s["offset"] == pa - s["start"]
                    and offset + size <= s["offset"] + s["file_size"] for s in loads):
                raise ValueError(f"Unmapped ELF metadata in program header {i}")
            continue
        if kind != PT_LOAD:
            raise ValueError(f"Unexpected program header {i} ({kind:#x}). Expected a static ELF.")
        if flags not in PERMISSIONS:
            raise ValueError(f"PT_LOAD {i} must be R, RX or RW, never writable and executable")
        if va != pa or pa < previous_end or not memory:
            raise ValueError(f"PT_LOAD {i} is empty, remapped, out of order or overlapping")
        if size > memory or offset < previous_file or offset + size > shoff:
            raise ValueError(f"PT_LOAD {i} has an invalid size, overlap or truncated file range")
        if align != 4096 or (pa - offset) % align:
            raise ValueError(f"PT_LOAD {i} has inconsistent 4 KiB alignment")
        end = pa + memory
        if flags == 6:
            if pa < DATA + shift or end > FAULT_AREA + shift:
                raise ValueError(f"PT_LOAD {i} escapes the writable block before the fault record")
        elif end >= DATA + shift or size != memory:
            raise ValueError(f"PT_LOAD {i} escapes the shared read-only block or lacks file bytes")
        loads.append(dict(index=i, offset=offset, start=pa, end=end, file_size=size,
                          memory_size=memory, flags=PERMISSIONS[flags]))
        previous_end, previous_file = end, offset + size
    if ([s["flags"] for s in loads] != ["RX", "R", "RW", "RW"]
            or loads[0]["start"] != ENTRY + shift or loads[0]["file_size"] < 4
            or loads[2]["start"] != DATA + shift or not loads[2]["file_size"] or loads[3]["file_size"]):
        raise ValueError("Expected file-backed entry, read-only constants, data and zero-fill BSS")
    return loads


def _sections(data, shoff, count, string_index, loads):
    # Current stripped lld output has five allocated sections. Verify that
    # their lengths agree with PT_LOAD, including all uninitialized BSS.
    def header(i):
        return SH.unpack_from(data, shoff + SH.size * i)

    _, kind, _, _, offset, size, *_ = header(string_index)
    if kind != 3 or offset + size > shoff:
        raise ValueError("Invalid section name table")
    names = bytes(data[offset:offset + size])
    expected = {b".text": (0, 1, 6), b".ARM.exidx": (1, ARM_EXIDX, 2),
                b".rodata": (1, 1, 2), b".data": (2, 1, 3), b".bss": (3, 8, 3)}
    ends = [s["start"] for s in loads]
    rodata = None
    for i in range(1, count):
        pos, kind, flags, addr, offset, size, *_ = header(i)
        end = names.find(b"\0", pos)
        if end < 0 or (kind != 8 and offset + size > shoff):
            raise ValueError(f"Malformed section {i}")
        name = names[pos:end]
        if not flags & 2:
            continue
        if name not in expected:
            raise ValueError(f"Unexpected or duplicate allocated section {i}")
        idx, wanted_type, wanted_flags = expected.pop(name)
        segment = loads[idx]
        if (not size or kind != wanted_type or flags & 7 != wanted_flags
                or addr < ends[idx] or addr + size > segment["end"]
                or (name != b".rodata" and addr != segment["start"])
                or offset - segment["offset"] != addr - segment["start"]
                or (kind != 8 and offset + size > segment["offset"] + segment["file_size"])):
            raise ValueError(f"{name.decode()} disagrees with PT_LOAD bounds or permissions")
        ends[idx] = addr + size
        if name == b".rodata":
            rodata = data[offset:offset+size]
    if expected or ends != [s["end"] for s in loads]:
        raise ValueError("Incomplete ELF sections or PT_LOAD size mismatch")
    return rodata


def audit(data, *, ram_shelf=False, bellatrix=False, power=False, translated=False, usb=False,
          high=False, store=False, cable=False, stock_return=False, boot_watch=False,
          live_watch=False, live_journal=False, live_power=False, read_only=False, lid=False, toprgu=False):
    """Return a JSON-ready binary report or raise ValueError on the first mismatch."""
    if type(toprgu) is not bool or (toprgu and (not stock_return or boot_watch or store or power)):
        raise ValueError("TOPRGU needs a standalone stock return reader without a host timer")
    if type(lid) is not bool or (lid and (not high or not bellatrix or store or power or stock_return)):
        raise ValueError("The Hall input test requires the high RAM diskless MDP profile")
    if type(read_only) is not bool or (read_only and (not high or store or bellatrix)):
        raise ValueError("Read-only snapshots require the diskless high RAM reader")
    if type(store) is not bool or (store and not high):
        raise ValueError("Simulator journal requires the high RAM reader")
    if type(high) is not bool or (high and (not ram_shelf or translated or usb or cable)):
        raise ValueError("High RAM requires a standalone RAM reader without translated DMA or USB")
    if type(live_power) is not bool or (live_power and (not live_journal or power is not True)):
        raise ValueError("Simulator live power requires the monitored journal and power telemetry")
    if high and power and not live_power:
        raise ValueError("High RAM telemetry requires the dedicated sim-live-power profile")
    if type(live_journal) is not bool or (live_journal and not (live_watch and store)):
        raise ValueError("Simulator live journal requires both the live watch and journal")
    if bellatrix and store and not live_journal:
        raise ValueError("Bellatrix storage requires the dedicated sim-live-journal profile")
    if type(stock_return) is not bool or (stock_return and not (high and bellatrix)):
        raise ValueError("Simulator stock return requires the high RAM Bellatrix reader")
    if type(boot_watch) is not bool or (boot_watch and not stock_return):
        raise ValueError("Simulator boot watch requires the stock return profile")
    if type(live_watch) is not bool or (live_watch and not boot_watch):
        raise ValueError("Simulator live watch requires the boot watch profile")
    shift = HIGH_OFFSET if high else 0
    if len(data) > MAX_BYTES:
        raise ValueError("Expected a stripped reader ELF no larger than 4 MiB")
    if data[:4] != b"\x7fELF":
        if b"PASS ROM eMMC FIT ARM32 AO5 DTB" in data:
            raise ValueError("QEMU reset ROM supplied. Select the ARM32 micro ELF instead.")
        raise ValueError("Expected a Zero ELF executable")
    if len(data) < ELF.size:
        raise ValueError("Truncated ELF header")
    (ident, kind, machine, version, entry, phoff, shoff, flags,
     ehsize, phsize, phnum, shsize, shnum, strings) = ELF.unpack_from(data)
    # lld sets GNU OSABI when retaining the versioned build marker.
    if (ident[4:7] != b"\1\1\1" or ident[7] not in (0, 3) or ident[8] != 0
            or machine != 40 or kind != 2 or version != 1
            or flags != 0x05000200):
        raise ValueError("Expected a little-endian ELF32 ARM executable (EABI5, soft-float)")
    if entry != ENTRY + shift:
        raise ValueError(f"Wrong entry point {entry:#x}. Expected {ENTRY + shift:#x}.")
    if (ehsize != ELF.size or phoff != ELF.size or phsize != PH.size or not 1 <= phnum <= 32
            or phoff + phnum * phsize > shoff):
        raise ValueError("Invalid ELF program header table")
    if (shsize != SH.size or not 0 < strings < shnum <= 64 or shoff % 4
            or shoff + shnum * shsize != len(data)):
        raise ValueError("Invalid ELF section table or trailing data")
    segments = _loads(data, phoff, phnum, shoff, shift)
    rodata = _sections(data, shoff, shnum, strings, segments)
    names, mask = _identity(data, rodata, ram_shelf, bellatrix, power, translated, usb,
                            high, store, cable, stock_return, boot_watch, live_watch, live_journal, live_power, read_only, lid, toprgu)
    profile = "ram-shelf-mdp" if bellatrix else "ram-shelf" if ram_shelf else "reading-room"
    if power or usb:
        profile = "bellatrix-reader" if power and usb else "bellatrix-usb" if usb else "bellatrix-power"
    if cable:
        profile = "bellatrix-cable"
    if translated:
        profile = "amaro-iova"
    if high:
        profile = "high-ram-mdp" if bellatrix else "sim-journal" if store else "high-ram"
    if stock_return:
        profile = "sim-boot-watch" if boot_watch else "sim-stock-return"
    if live_watch:
        profile = "sim-live-journal" if live_journal else "sim-live-watch"
    if live_power:
        profile = "sim-live-power"
    if read_only:
        profile = "sim-read-only"
    if lid:
        profile = "sim-lid"
    if toprgu:
        profile = "sim-toprgu"
    return dict(profile=profile, features=names, feature_mask=mask, format="ELF32",
                machine="ARM", entry=entry, elf_flags=flags, file_size=len(data),
                sha256=hashlib.sha256(data).hexdigest(), segments=segments,
                ro_headroom=DATA + shift - segments[1]["end"],
                rw_headroom=FAULT_AREA + shift - segments[-1]["end"],
                hardware_ready=False)


def audit_file(path, *, ram_shelf=False, bellatrix=False, power=False, translated=False, usb=False,
               high=False, store=False, cable=False, stock_return=False, boot_watch=False,
               live_watch=False, live_journal=False, live_power=False, read_only=False, lid=False, toprgu=False):
    """Inspect an existing regular file, without opening symlinks or device nodes."""
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
        raise ValueError("Select a regular ELF file up to 4 MiB, without symlinks")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Input changed before opening")
        data = stream.read(MAX_BYTES + 1)
    return audit(data, ram_shelf=ram_shelf, bellatrix=bellatrix, power=power, translated=translated,
                 usb=usb, high=high, store=store, cable=cable, stock_return=stock_return,
                 boot_watch=boot_watch, live_watch=live_watch, live_journal=live_journal,
                 live_power=live_power, read_only=read_only, lid=lid, toprgu=toprgu)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path, help="Stripped ARM32 micro release ELF")
    parser.add_argument("--ram-shelf", action="store_true", help="Require the diskless reader profile")
    parser.add_argument("--sim-toprgu", action="store_true", help="Require the inherited simulator timer profile")
    parser.add_argument("--sim-lid", action="store_true", help="Require the isolated Hall input reader")
    parser.add_argument("--sim-read-only", action="store_true", help="Require a diskless snapshot build")
    parser.add_argument("--sim-journal", action="store_true", help="Require the simulated journal device build")
    parser.add_argument("--sim-stock-return", action="store_true", help="Require the Bellatrix guest reset build")
    parser.add_argument("--sim-boot-watch", action="store_true", help="Require the simulated boot watch build")
    parser.add_argument("--sim-live-power", action="store_true", help="Require monitored journal and PMIC telemetry")
    parser.add_argument("--sim-live-journal", action="store_true", help="Require the monitored Bellatrix journal reader")
    parser.add_argument("--sim-live-watch", action="store_true", help="Require the simulated reader heartbeat build")
    parser.add_argument("--high-ram", action="store_true", help="Require relocated RAM, optionally with --bellatrix")
    parser.add_argument("--translated-dma", action="store_true", help="Require the translated amaro32 display profile")
    parser.add_argument("--bellatrix-cable", action="store_true", help="Require local boot with opt-in USB")
    parser.add_argument("--bellatrix-usb", action="store_true", help="Check the virtual USB import profile")
    parser.add_argument("--bellatrix-power", action="store_true", help="Require the virtual PMIC reader")
    parser.add_argument("--bellatrix", action="store_true", help="Require the diskless MDP comparison build")
    parser.add_argument("--json", action="store_true")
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
    try:
        ram = (args.ram_shelf or args.sim_journal or args.high_ram or args.bellatrix or args.bellatrix_power
               or args.bellatrix_usb or args.translated_dma)
        result = audit_file(args.elf, ram_shelf=ram, high=args.high_ram or args.sim_journal,
                            store=args.sim_journal, read_only=args.sim_read_only, lid=args.sim_lid, translated=args.translated_dma,
                            bellatrix=args.bellatrix or args.bellatrix_power or args.bellatrix_usb,
                            power=args.bellatrix_power, usb=args.bellatrix_usb, cable=args.bellatrix_cable,
                            stock_return=args.sim_stock_return, boot_watch=args.sim_boot_watch,
                            live_watch=args.sim_live_watch, live_journal=args.sim_live_journal,
                            live_power=args.sim_live_power, toprgu=args.sim_toprgu)
    except (OSError, ValueError) as error:
        if args.json:
            print(json.dumps(dict(hardware_ready=False, error=str(error))))
        else:
            print(f"Rejected: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Zero {result['profile']} | ARM ELF32 | entry {result['entry']:#x} | {result['file_size']} bytes")
        print(f"SHA-256 {result['sha256']}")
        for s in result["segments"]:
            print(f"LOAD {s['index']} {s['flags']:2} [{s['start']:#x}, {s['end']:#x}) "
                  f"file {s['file_size']} B, memory {s['memory_size']} B")
        print(f"Space before data {result['ro_headroom']} B, before fault record {result['rw_headroom']} B")
        print("Static build checks passed. Hardware readiness remains unverified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
