"""Test a returning Zero startup diagnostic with a synthetic ARM32 caller."""
import hashlib
import json
import mmap
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time

from . import (battery, entry_audit, fault_record, irq_trial, native_image, ram_map,
               ram_shelf, return_elf, return_map)

RETURNED, LOST = 0x52544E33, 0x4C4F5354
RAM = ram_map.DRAM[0]
LOW = (0x40008000, 0x41480DF8)
DTB = ram_map.DTB
GUARD_SIZE = 0x4000


def _build(work, base, cfg=None):
    script = work / "layout.ld"
    source = Path(__file__).with_name("return_probe.rs")
    script.write_text(f"PROBE_BASE = {base:#x};\n" + source.with_suffix(".ld").read_text())
    elf = work / ((cfg or "normal") + ".elf")
    entry_audit.compile_arm(source, elf, script, "armv7a-none-eabi", cfg=cfg)
    return elf, return_elf.audit(elf.read_bytes(), base)


def _regs(text):
    return {int(i): int(v, 16) for i, v in re.findall(r"\bR(\d\d)=([0-9a-fA-F]+)\b", text)}


def _verify(regs, image, expected):
    codes = [regs.get(i) for i in (4, 5, 0)]
    start, end = image["entry"], image["segments"][0]["end"]
    if (codes != expected or regs.get(12) != RETURNED or regs.get(13) != image["stack_end"]
            or [regs.get(i) for i in (6, 7, 8)] != [66, 77, 88]
            or (regs.get(9, 0) & 0x3FF) != 0x1D3 or regs.get(10, 1) % 32
            or any(not start <= regs.get(i, 0) < end for i in (10, 14, 15))):
        raise RuntimeError("Unverified ARM32 return or caller state")
    return codes


def _digest(memory, start, end):
    with memoryview(memory)[start-RAM:end-RAM] as span:
        return hashlib.sha256(span).digest()


def _snapshot(memory, image):
    base = image["entry"]
    return tuple(_digest(memory, lo, hi) for lo, hi in (
        LOW, (DTB, ram_map.DTB_LIMIT), (base, image["stack_start"]),
        (image["stack_end"], base + return_map.SIZE)))


def _prepare(memory, image, data, tree):
    if memory[DTB-RAM:DTB-RAM+len(tree)] != tree:
        raise RuntimeError("Unexpected device tree in simulated RAM")
    for segment in image["segments"][:2]:
        n, src, dest = segment["file_size"], segment["offset"], segment["start"]-RAM
        if memory[dest:dest+n] != data[src:src+n]:
            raise RuntimeError("Simulated load differs from audited ARM32 ELF")
    bottom = image["stack_start"] - RAM
    top = image["stack_end"] - RAM
    # Pattern-fill the stack and both red zones while the CPU is stopped.
    # Verify these bytes and the entire normal reader window at final stop.
    memory[bottom-GUARD_SIZE:bottom] = b"\xa5" * GUARD_SIZE
    memory[bottom:top] = b"\xcc" * (top-bottom)
    memory[top:top+GUARD_SIZE] = b"\x5a" * GUARD_SIZE
    return _snapshot(memory, image)


def _finish(memory, image, before):
    if before != _snapshot(memory, image):
        raise RuntimeError("Diagnostic modified a protected RAM window")
    bottom = image["stack_start"] - RAM
    top = image["stack_end"] - RAM
    if (memory[bottom:bottom+1024] != b"\xcc" * 1024
            or memory[top-40:top] == b"\xcc" * 40):
        raise RuntimeError("Missing stack use or exhausted diagnostic stack margin")


def _observe(vm, memory, image, data, tree, expected):
    monitor = entry_audit.Monitor(vm)
    if monitor.command("query-block") or monitor.command("query-status")["running"]:
        raise RuntimeError("Expected paused diskless CPU")
    before = _prepare(memory, image, data, tree)
    monitor.command("cont")
    while True:
        regs = _regs(monitor.regs())
        if regs.get(12) in (RETURNED, LOST):
            break
        time.sleep(.005)
    monitor.command("stop")
    codes = _verify(_regs(monitor.regs()), image, expected)
    if monitor.command("query-status")["running"] or monitor.resets:
        raise RuntimeError("Unverified stop or unexpected reset during return trial")
    _finish(memory, image, before)
    monitor.command("quit")
    if vm.wait(timeout=2) or monitor.resets:
        raise RuntimeError("Unexpected QEMU exit or reset during return trial")
    return codes


def _case(qemu, stub, binary, tree, expected, *, control=False):
    elf, image = binary
    data = elf.read_bytes()
    if return_elf.audit(data, image["entry"]) != image:
        raise RuntimeError("ARM32 diagnostic changed after validation")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dtb, trace, ram = root / "tree", root / "trace", root / "ram"
        dtb.write_bytes(tree)

        def path(p):
            return str(p.absolute()).replace(",", ",,")

        args = [qemu, "-M", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-S", "-no-reboot", "-display", "none", "-serial", "null",
                "-nic", "none", "-kernel", stub, "-device", "loader,file=" + path(elf),
                "-device", f"loader,file={path(dtb)},addr={DTB:#x},force-raw=on",
                "-object", f"memory-backend-file,id=memory,size=1G,mem-path={path(ram)},share=on",
                "-qmp", "stdio", "-trace", "enable=memory_region_ops_*,file=" + path(trace)]
        with ram.open("x+b") as stream:
            stream.truncate(1 << 30)
            with mmap.mmap(stream.fileno(), 0) as memory, subprocess.Popen(
                    args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
                try:
                    codes = _observe(vm, memory, image, data, tree, expected)
                finally:
                    if vm.poll() is None:
                        vm.kill()
                        vm.wait(timeout=2)
        if trace.stat().st_size > 1024:
            raise RuntimeError("Excessive modeled I/O during return trial")
        entry_audit.check_trace(trace.read_text(), control=control)
        return codes


def _continue_reader(qemu, stub, binary, reader, tree):
    """Use the same diskless reader snapshot as the direct startup trial."""
    from .readiness import boot, trace_counts
    elf, image = binary
    if return_elf.audit(elf.read_bytes(), image["entry"]) != image:
        raise RuntimeError("Unexpected test caller ELF")
    reader = reader.absolute()
    kernel, dtb, shelf = (reader / name for name in ("reader.elf", "tree.dtb", "shelf.bin"))
    data, size = kernel.read_bytes(), shelf.stat().st_size
    identity = native_image.audit(data, ram_shelf=True)
    if dtb.read_bytes() != tree or native_image.ENTRY != LOW[0]:
        raise RuntimeError("Reader and caller handoff disagree")
    ram_map.validate(tree, data, size)
    count = (size - ram_shelf.HEADER) // ram_shelf.PAGE
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        ram, trace = folder / "ram", folder / "trace"
        with ram.open("x+b") as stream:
            stream.truncate(1 << 30)
        args = [qemu, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-no-reboot", "-kernel", stub,
                "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                + str(ram).replace(",", ",,") + ",share=on",
                "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,"),
                *ram_shelf._loader(elf), *ram_shelf._loader(kernel), *ram_shelf._loader(dtb, DTB),
                *ram_shelf._loader(shelf, ram_map.SHELF_START), *battery.loader()]
        with fault_record.watch(ram):
            outcome = boot(args, shelf_records=count)
        if outcome != "read, sleep, wake, exit" or trace_counts(trace)["mmc"]:
            raise RuntimeError("Unexpected diskless continuation or MMC activity")
        with ram.open("rb") as stream:
            stream.seek(image["stack_end"] - RAM - 16)
            if stream.read(16) != struct.pack("<4I", 0, 4, 10, RETURNED):
                raise RuntimeError("Missing caller evidence before reader startup")
        if kernel.read_bytes() != data or dtb.read_bytes() != tree:
            raise RuntimeError("Diskless reader or tree changed during test")
    return dict(reader_sha256=identity["sha256"], caller_sha256=image["sha256"],
                codes=[4, 10, 0], outcome=outcome, mmc_events=0)


def run(qemu, dtb, reader):
    """Build only in temporary directories, using a saved tree and Linux map."""
    iomem = dtb.with_name("iomem.txt")
    if not iomem.is_file():
        return "not run"
    if dtb.stat().st_size > ram_map.DTB_LIMIT - DTB or iomem.stat().st_size > 1 << 20:
        raise ValueError("Oversized offline AO5 capture")
    tree, resources = dtb.read_bytes(), iomem.read_text()
    placements = [return_map.validate(tree, resources, base) for base in return_elf.BASES]
    invalid = next(raw for name, _, raw in irq_trial.cases(tree) if name == "timer_ppi")
    for placement in placements:
        base = placement["base"]
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            normal, fault, chain = (_build(work, base, cfg)
                                    for cfg in (None, "return_fault", "return_reader"))
            if len({item[1]["sha256"] for item in (normal, fault, chain)}) != 3:
                raise RuntimeError("Missing distinct exception rehearsal")
            # Only the QEMU harness sets a new test entry point.
            entry = f"    mov x9, #{base:#x}\n    msr elr_el2, x9"
            stub = entry_audit.make_stub(work, entry)
            control = work / "control"
            control.mkdir()
            trace_stub = entry_audit.make_stub(control, entry + "\n    ldr x10, =0x11002014\n    ldr w11, [x10]")
            _case(qemu, trace_stub, normal, tree, [4, 0, 0], control=True)
            cases = {}
            for name, binary, raw, expected in (
                    ("retry", normal, tree, [4, 0, 0]),
                    ("header", normal, bytes(4) + tree[4:], [4, 6, 6]),
                    ("timer", normal, invalid, [4, 7, 7]),
                    ("undefined", fault, tree, [4, 10, 0]),
                    ("declined", chain, invalid, [4, 10, 7])):
                cases[name] = _case(qemu, stub, binary, raw, expected)
            continuation = _continue_reader(qemu, stub, chain, reader, tree)
            placement.update(normal_sha256=normal[1]["sha256"], fault_sha256=fault[1]["sha256"],
                             cases=cases, continuation=continuation, trace_control_reads=1,
                             stack_start=normal[1]["stack_start"],
                             stack_end=normal[1]["stack_end"])
    return dict(simulation="passed", hardware_ready=False, caller="synthetic ARM32",
                placements=placements, isolated_mmio_events=0, isolated_resets=0,
                isolated_protected_windows_unchanged=True)


if __name__ == "__main__":
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        amaro.reading_room(Path(tmp), amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB, Path(tmp)), indent=2))
