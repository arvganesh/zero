"""Exercise RAM-only reader rollback in a fresh amaro32 simulator.

The Mac prepares inputs once. Only the synthetic ROM can populate the
execution window. No loader devices, card images or physical interfaces.
"""
from dataclasses import dataclass
import hashlib
import json
import mmap
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import zlib

from . import (boot_once_trial, fault_record, fault_trial, high_trial, ram_map, ram_shelf,
               slot_map, slot_watch)
from .slot_map import ACTIVE, CANDIDATE, FALLBACK, SCRATCH, SIZE

RAM = high_trial.RAM
END = 0x47E00000
MARK = 0x46400080
STARTED, STALLED = 0x54524941, 0x48414E47
POISON = 0xD7
TREE_SIZE = ram_map.DTB_LIMIT - ram_map.DTB
TRIAL, RESCUE, PARK = 1, 2, 3
# Observer mode, first decision, final destination.
CASES = {
    "absent": ("normal", 1, RESCUE),
    "torn": ("normal", 2, RESCUE),
    "changed_image": ("normal", 4, RESCUE),
    "accepted": ("normal", 5, TRIAL),
    "idle_entry": ("idle", 5, RESCUE),
    "page_stall": ("late", 5, RESCUE),
    "bad_fallback": ("park", 6, PARK),
    "cut_ticket": ("interrupt", 2, RESCUE),
    "cut_copy": ("interrupt", 1, RESCUE),
    "bad_readback": ("park", 7, PARK),
    "bad_tree": ("park", 8, PARK),
    "bad_shelf": ("park", 9, PARK),
}
DIAGNOSTICS = ("cut_ticket", "cut_copy", "bad_readback")
BUDGET = dict(normal=31, idle=4, late=6, park=31, interrupt=3)
BANK = ram_map.RETAINED_START
BANK_END = BANK + ram_map.RETAINED_SIZE
PROTECTED = (
    (BANK - 4096, BANK), (BANK_END, BANK_END + 4096),
    (RAM, high_trial.LOW_END), (ram_map.DTB, ram_map.DTB_LIMIT),
    (SCRATCH + 32, SCRATCH + 0x18000), (SCRATCH + 0x1C000, SCRATCH + 0x20000),
    (ram_map.SHELF_START, ram_map.SHELF_START + ram_shelf.CAPACITY),
    (FALLBACK, FALLBACK + SIZE), (CANDIDATE, CANDIDATE + SIZE),
)


def _rom(root, fallback, tree, shelf, diagnostic=None, *, gauge=None, light=None):
    from . import light_profile
    source = Path(__file__).with_name("slot_rom.rs")
    if diagnostic is not None and diagnostic not in DIAGNOSTICS:
        raise ValueError("Unknown ROM diagnostic")
    if gauge is not None and (diagnostic is not None or type(gauge) is not int
                              or not 0 <= gauge <= 0xffffffff):
        raise ValueError("Expected a single gauge word for a normal launch")
    if light is not None and (diagnostic is not None or not light_profile.valid(light)):
        raise ValueError("Expected a valid lighting profile for a normal launch")
    name = "gauge" if gauge is not None else diagnostic or "slot"
    binary = root / (name + (f"-light-{light:x}" if light is not None else "") + ".bin")
    env = dict(os.environ, ZERO_FALLBACK_CRC=str(zlib.crc32(fallback)),
               ZERO_TREE_CRC=str(zlib.crc32(tree)), ZERO_SHELF_CRC=str(zlib.crc32(shelf)))
    if gauge is not None:
        env["ZERO_INITIAL_GAUGE"] = str(gauge)
    if light is not None:
        env["ZERO_INITIAL_LIGHT"] = str(light)
    subprocess.run(["rustc", "--edition", "2024", "--target", "aarch64-unknown-none",
                    *(["--cfg", "mac_gauge"] if gauge is not None else []),
                    *(["--cfg", "mac_light"] if light is not None else []),
                    "-C", "panic=abort", "-C", "link-arg=-T" + str(source.with_name("reset.ld")),
                    "-C", "link-arg=--oformat=binary", "-C", "opt-level=s", "-Dwarnings",
                    *(["--cfg", diagnostic] if diagnostic else []), source, "-o", binary], check=True, timeout=30, env=env)
    if not 0 < binary.stat().st_size <= 65536:
        raise ValueError("Invalid slot ROM length")
    binary.chmod(0o400)
    return binary


def _candidates(atlas):
    """Build each variant in an isolated source tree. Keep the reader untouched."""
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        fault_trial._stage(root)

        def build():
            return fault_trial._compile(root, atlas, features="high-ram").read_bytes()

        micro = root / "src/bin/micro.rs"
        entry = 'extern "C" fn reader() -> ! {'
        fault_trial._replace(micro, entry, entry +
                             f"\n    unsafe {{ ({MARK:#x} as *mut u32).write_volatile({STARTED:#x}); }}")
        yield "normal", build()
        room = root / "src/bin/room.rs"
        read = "let e = power::input(device);"
        fault_trial._replace(room, read, f"""if s.p == 2 {{
                unsafe {{
                    ({MARK:#x} as *mut u32).write_volatile({STALLED:#x});
                    core::arch::asm!("dsb sy", "2: b 2b", options(noreturn));
                }}
            }}
            {read}""")
        yield "late", build()
        fault_trial._replace(root / "src/bin/entry_guard.S", "_start:\n",
                             "_start:\n    wfi\n    b _start\n")
        yield "idle", build()


@dataclass(frozen=True)
class Inputs:
    tree: bytes
    shelf: bytes
    fallback: bytes
    trial: bytes
    ticket: bytes


def _flip(data, offset):
    value = bytearray(data)
    value[offset] ^= 1
    return bytes(value)


def _inputs(name, tree, shelf, fallback, variants):
    mode, _, _ = CASES[name]
    trial = variants.get(mode, variants["normal"])
    _, ticket = boot_once_trial._inputs("empty" if name == "absent" else name, trial)
    if name == "changed_image":
        trial = _flip(trial, 0x8000)
    if name == "bad_fallback":
        fallback = _flip(fallback, 0x8000)
    if name == "bad_tree":
        tree = _flip(tree, 0)
    if name == "bad_shelf":
        shelf = _flip(shelf, ram_shelf.HEADER)
    return Inputs(tree, shelf, fallback, trial, ticket)


def _protected(memory):
    return tuple(high_trial._digest(memory, a, b) for a, b in PROTECTED)


def _seed(path, inputs):
    with path.open("x+b") as stream:
        stream.truncate(1 << 30)
        with mmap.mmap(stream.fileno(), 0) as memory:
            high_trial._seed(memory)
            for guard in (BANK - 4096, BANK_END):
                memory[guard-RAM:guard-RAM+4096] = b"\x93" * 4096
            chunk = bytes([POISON]) * (1 << 20)
            for addr in range(ACTIVE, END, len(chunk)):
                memory[addr-RAM:addr-RAM+len(chunk)] = chunk
            for addr, data in ((ram_map.DTB, inputs.tree), (ram_map.SHELF_START, inputs.shelf),
                               (FALLBACK, inputs.fallback), (CANDIDATE, inputs.trial),
                               (SCRATCH, inputs.ticket + bytes(16))):
                memory[addr-RAM:addr-RAM+len(data)] = data
            return _protected(memory), high_trial._digest(memory, ACTIVE, END)


def _stages(mode):
    start = ["paused"] + ([mode] if mode != "normal" else [])
    return start + ([] if mode == "park" else ["home", "wake"]) + ["exit"]


def _check(memory, before, inputs, name, stage):
    mode, first, target = CASES[name]
    if _protected(memory) != before[0]:
        raise RuntimeError("Protected slot, guard, first RAM bank, tree or shelf changed")
    early = stage in ("idle", "late")
    reset = mode in ("idle", "late") and not early
    selected = TRIAL if early else target
    if stage == "paused":
        record = inputs.ticket + bytes(16)
    elif stage == "interrupt":
        record = bytes(4) + inputs.ticket[4:] + bytes(16) if name == "cut_ticket" else bytes(32)
    else:
        record = bytes(16) + struct.pack("<4I", 1 + reset, first, 1 if reset else first, selected)
    if memory[SCRATCH-RAM:SCRATCH-RAM+32] != record:
        raise RuntimeError("Unexpected ticket or reset selection history")
    if stage != "paused" and (name == "bad_readback" or (stage == "interrupt" and name == "cut_copy")):
        if name == "cut_copy":
            partial = inputs.trial[:SIZE//2] + bytes([POISON]) * (SIZE//2)
        else:
            partial = _flip(inputs.trial, 0x8000)
        if (memory[ACTIVE-RAM:ACTIVE+SIZE-RAM] != partial
                or memory[ACTIVE+SIZE-RAM:END-RAM] != bytes(END-ACTIVE-SIZE)):
            raise RuntimeError("Missing incomplete copy or readback corruption evidence")
        return
    if stage in ("paused", "interrupt") or selected == PARK:
        if high_trial._digest(memory, ACTIVE, END) != before[1]:
            raise RuntimeError("Execution window modified before admission")
        return

    # Check the installed bytes independently of the ROM's own report.
    # At WFI no part of the candidate has used a stack or initialized data.
    expected = inputs.trial if selected == TRIAL else inputs.fallback
    span = SIZE if stage == "idle" else 2 << 20
    if memory[ACTIVE-RAM:ACTIVE-RAM+span] != expected[:span]:
        raise RuntimeError("Running reader differs from selected copy")
    marker = STALLED if stage == "late" else STARTED if selected == TRIAL and not early else 0
    if struct.unpack_from("<I", memory, MARK-RAM)[0] != marker:
        raise RuntimeError("Missing trial marker or stale private task state")
    offset = high_trial.FAULT
    if fault_record.decode(memory[offset:offset+fault_record.SIZE]) is not None:
        raise RuntimeError("Unexpected high reader terminal fault")
    # The entire work area can be inspected before the first ARM stack
    # access. Once running, sample the unmapped gap and unused driver slot.
    clear = ([(ACTIVE + SIZE, END)] if stage == "idle" else
             [(0x47400000, 0x47800000), (0x47C00000, END)])
    for lo, hi in clear:
        if memory[lo-RAM:hi-RAM] != bytes(hi-lo):
            raise RuntimeError("Stale data in the reader work area")


def _case(qemu, folder, rom, count, name, inputs, *, progress=None):
    mode, first, target = CASES[name]
    path, trace = folder / "ram", folder / "trace"
    before = _seed(path, inputs)
    seconds = BUDGET[mode]
    args = [qemu, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
            "-nodefaults", "-display", "none", "-nic", "none", "-S", "-no-shutdown",
            "-bios", rom, "-action", "watchdog=reset",
            "-global", f"amaro-boot-deadline.timeout-ns={seconds * 10**9}",
            "-global", "amaro-boot-deadline.once=on",
            "-object", "memory-backend-file,id=memory,size=1G,mem-path="
            + str(path).replace(",", ",,") + ",share=on",
            "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,"),
            "-qmp", "stdio"]
    stages = []
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as memory:
        def checkpoint(stage):
            _check(memory, before, inputs, name, stage)
            bank = memory[BANK-RAM:BANK_END-RAM]
            if progress is None:
                if any(bank):
                    raise RuntimeError("Unrequested journal write")
            else:
                progress.check(stage, bank)
            stages.append(stage)

        uart, peer = socket.socketpair()
        with uart, peer:
            fd = peer.fileno()
            args.extend(["-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart"])
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  pass_fds=(fd,), bufsize=0) as vm:
                peer.close()
                try:
                    observation = slot_watch.observe(vm, uart, memory, folder, count, mode,
                                                     checkpoint, progress=progress)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=3)
        checkpoint("exit")
    if stages != _stages(mode):
        raise RuntimeError("Missing slot selection evidence")
    if target == PARK:
        if trace.stat().st_size or observation["screens"]:
            raise RuntimeError("Rejected ROM inputs reached a peripheral")
    else:
        high_trial._trace(trace, observation["screens"])
    # A cut inside the ROM precedes publication of a selection. Only
    # completed decisions are recorded, independently of watchdog count.
    decisions = [first, 1] if mode in ("idle", "late") else [first]
    return dict(**observation, completed_decisions=decisions, diagnostic_rom=name in DIAGNOSTICS,
                selected={TRIAL: "trial", RESCUE: "fallback", PARK: "none"}[target],
                checkpoints=stages, request_cleared=True, virtual_budget_seconds=seconds)


def run(qemu, tree, iomem, shelf, work):
    import amaro
    atlas, _ = amaro.room.fonts(amaro.OUT)
    reader = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
    fallback = slot_map.prepare(tree, iomem, shelf, reader)
    elfs = dict(_candidates(atlas))
    variants = {key: slot_map.prepare(tree, iomem, shelf, elf) for key, elf in elfs.items()}
    if (len({raw[:2 << 20] for raw in [fallback, *variants.values()]}) != 4
            or variants["idle"][0x8000:0x8004] != struct.pack("<I", 0xe320f003)):
        raise RuntimeError("Missing unique executable images or idle instruction")
    count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    tree = bytes(tree).ljust(TREE_SIZE, b"\0")
    shelf = bytes(shelf).ljust(ram_shelf.CAPACITY, b"\0")
    cases = {}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        roms = {cfg: _rom(root, fallback, tree, shelf, cfg) for cfg in (None, *DIAGNOSTICS)}
        originals = {cfg: path.read_bytes() for cfg, path in roms.items()}
        if len(set(originals.values())) != len(roms):
            raise RuntimeError("Missing distinct ROM diagnostics")
        for name in CASES:
            cfg = name if name in DIAGNOSTICS else None
            rom = roms[cfg]
            inputs = _inputs(name, tree, shelf, fallback, variants)
            with tempfile.TemporaryDirectory(dir=root) as attempt:
                try:
                    cases[name] = _case(qemu, Path(attempt), rom, count, name, inputs)
                except Exception as error:
                    error.add_note(f"RAM slot trial {name}")
                    raise
            if rom.read_bytes() != originals[cfg]:
                raise RuntimeError("ROM changed during the trial")
    # Keep fingerprints of private-input-dependent ROMs out of the shared report.
    return dict(simulation="passed", hardware_ready=False, physical_recovery_verified=False,
                physical_ownership_verified=False, storage_devices=0, mmc_events=0,
                reader_sha256=hashlib.sha256(reader).hexdigest(),
                candidates={key: hashlib.sha256(elf).hexdigest() for key, elf in elfs.items()},
                source_bytes=SIZE, active_bytes=END-ACTIVE, records=count, cases=cases,
                protected_bank_unchanged=True, sources_unchanged=True, host_reload=False,
                fallback="high-ram Zero in retained simulator memory")


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        payload = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), payload, root),
                         indent=2))
