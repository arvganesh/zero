"""Offline AO5 entry exercise. No disk, firmware, network or physical device."""
import hashlib
import json
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import time

from .inspect_ao5 import inspect_elf
from .native_image import ELF, PH, SH, PT_LOAD, ARM_EXIDX, GNU_STACK, PERMISSIONS

ENTRY, STACK, TOP = 0x40008000, 0x40014000, 0x40018000
FINISHED, WAITING = 0x494E4B31, 0x48414E47
CASE_SECONDS, WAIT_SECONDS = 5, 0.20
ROOT = Path(__file__).resolve().parents[1]


def compile_arm(source, output, script, target, *, cfg=None):
    subprocess.run(["rustc", "--edition", "2024", "--target", target, "-C", "panic=abort",
                    "-C", "link-arg=-zmax-page-size=4096", "-C", f"link-arg=-T{script}",
                    "-C", "opt-level=s", *(["--cfg", cfg] if cfg else []), source, "-o", output],
                   check=True, timeout=30)


def audit_probe(data):
    """Verify the linked diagnostic, including its sole writable NOBITS allocation."""
    if inspect_elf(data) != ("arm", ENTRY):
        raise ValueError("Wrong AO5 diagnostic entry")
    return _audit_arm(data, ENTRY, STACK, TOP)


def _audit_arm(data, entry, stack, top):
    """Check the linked text, constants and single zero-fill stack of a small ARM test."""
    if not ELF.size <= len(data) <= 4 << 20:
        raise ValueError("Expected a bounded ARM executable")
    (ident, kind, machine, version, start, phoff, shoff, flags, ehsize, stride, count,
     shsize, shnum, names) = ELF.unpack_from(data)
    if (ident != b"\x7fELF\x01\x01\x01" + bytes(9) or machine != 40 or start != entry
            or kind != 2 or version != 1 or flags != 0x05000200 or ehsize != ELF.size
            or phoff != ELF.size or stride != PH.size or count != 5
            or shsize != SH.size or not 0 < names < shnum <= 64
            or shoff + shnum * SH.size != len(data)):
        raise ValueError("Unexpected diagnostic ELF layout")
    rows = [PH.unpack_from(data, phoff + i*stride) for i in range(count)]
    if [row[0] for row in rows] != [PT_LOAD]*3 + [GNU_STACK, ARM_EXIDX]:
        raise ValueError("Unexpected diagnostic program headers")
    previous, file_end = entry, phoff + count*stride
    segments = []
    for row, mode in zip(rows[:3], (5, 4, 6)):
        _, off, va, pa, size, mem, permission, align = row
        if (not mem or va != pa or pa < previous or off < file_end or off + size > shoff
                or permission != mode or align != 4096 or (off-pa) % align):
            raise ValueError("Invalid or overlapping diagnostic load")
        if mode == 6:
            if size or pa != stack or pa + mem != top:
                raise ValueError("Expected one zero-fill stack of the specified size")
        elif size != mem or pa + mem > stack or (mode == 5 and (pa != entry or size < 4)):
            raise ValueError("Diagnostic code or constants overlap the stack")
        previous, file_end = pa + mem, off + size
        segments.append(dict(start=pa, end=previous, offset=off, file_size=size,
                             memory_size=mem, flags=PERMISSIONS[permission]))
    if rows[3][1:] != (0, 0, 0, 0, 0, 6, 0):
        raise ValueError("Unexpected GNU stack flags")
    _, off, va, pa, size, mem, mode, _ = rows[4]
    if (va != pa or mode != 4 or size != mem or not 0 < size <= rows[1][4]
            or off != rows[1][1] or pa != rows[1][3]):
        raise ValueError("Invalid ARM exception index")

    def section(index):
        return SH.unpack_from(data, shoff + SH.size*index)

    _, stype, _, _, off, length, *_ = section(names)
    if stype != 3 or off + length > shoff:
        raise ValueError("Invalid section names")
    strings = data[off:off+length]
    found = False
    for i in range(shnum):
        name, kind, attrs, addr, offset, size, *_ = section(i)
        if attrs & 3 != 3:
            continue
        if (found or strings[name:name+7] != b".stack\0" or kind != 8 or attrs != 3
                or addr != stack or size != top-stack or offset != rows[2][1]):
            raise ValueError("Expected only the allocated .stack NOBITS section to be writable")
        found = True
    if not found:
        raise ValueError("Missing diagnostic stack section")
    return dict(entry=entry, segments=segments, stack_start=stack, stack_end=top,
                sha256=hashlib.sha256(data).hexdigest())


def check_trace(text, *, control=False):
    """The sole exception to an empty trace is one CPU0 UART status read."""
    if control:
        if not re.fullmatch(r"memory_region_ops_read cpu 0 mr 0x[0-9a-f]+ addr 0x11002014 "
                            r"value 0x[0-9a-f]+ size 4 name 'serial'\n?", text):
            raise ValueError("Expected exactly one modeled UART read in the tracing control")
    elif text:
        raise ValueError("Unexpected MMIO during isolated diagnostic")


class Monitor:
    """One deadline covers the greeting, command replies, events and polls."""

    def __init__(self, vm, seconds=CASE_SECONDS):
        self.vm = vm
        self.deadline = time.monotonic() + seconds
        self.pending = b""
        self.resets = 0
        if "QMP" not in self.message():
            raise RuntimeError("Missing QMP greeting")
        self.command("qmp_capabilities")

    def message(self):
        while b"\n" not in self.pending:
            left = self.deadline - time.monotonic()
            if left <= 0 or not select.select([self.vm.stdout], [], [], left)[0]:
                raise TimeoutError("QMP response deadline expired")
            chunk = os.read(self.vm.stdout.fileno(), 16384)
            if not chunk:
                raise RuntimeError("QEMU closed the monitor")
            self.pending += chunk
            if len(self.pending) > 65536:
                raise RuntimeError("Oversized QMP response")
        line, self.pending = self.pending.split(b"\n", 1)
        return json.loads(line)

    def command(self, name, /, **args):
        cmd = json.dumps(dict(execute=name, arguments=args)).encode() + b"\n"
        self.vm.stdin.write(cmd)
        self.vm.stdin.flush()
        while time.monotonic() < self.deadline:
            answer = self.message()
            if "return" in answer:
                return answer["return"]
            if "error" in answer:
                raise RuntimeError(f"QEMU rejected {name}")
            self.event(answer)
        raise TimeoutError("QMP command deadline expired")

    def event(self, answer):
        if answer.get("event") == "RESET":
            if answer["data"].get("guest") is not False:
                raise RuntimeError("Unexpected guest reset")
            self.resets += 1

    def regs(self):
        return self.command("human-monitor-command", **{"command-line": "info registers"})


def observe(qemu, stub, image, dtb, trace, *, hang=False):
    """Poll CPU0 registers with a deadline on every QMP read, including shutdown."""
    def loader(path):
        return f"loader,file={str(path).replace(',', ',,')}"

    if trace.exists():
        raise ValueError("Trace file must be fresh")
    args = [qemu, "-M", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot",
            "-display", "none", "-serial", "null", "-nic", "none", "-kernel", stub,
            "-device", loader(image), "-device", loader(dtb) + ",addr=0x44000000,force-raw=on",
            "-qmp", "stdio", "-trace", f"enable=memory_region_ops_*,file={str(trace).replace(',', ',,')}"]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
        try:
            monitor = Monitor(vm)
            if monitor.command("query-block"):
                raise RuntimeError("Unexpected storage attached to entry audit")
            wait_start = None
            while True:
                text = monitor.regs()
                regs = {k: int(v, 16) for k, v in re.findall(r"(R\d\d)=([0-9a-fA-F]+)", text)}
                marker = regs.get("R12")
                if marker == FINISHED:
                    if hang:
                        raise ValueError("Injected wait unexpectedly completed")
                    break
                if hang and marker == WAITING:
                    if wait_start is None:
                        wait_start = time.monotonic()
                    elif time.monotonic() - wait_start >= WAIT_SECONDS:
                        regs["wait_ms"] = int((time.monotonic() - wait_start) * 1000)
                        break
                elif wait_start is not None:
                    raise ValueError("Injected wait lost its marker")
                if trace.exists() and trace.stat().st_size > 4096:
                    raise ValueError("Excessive MMIO trace")
                time.sleep(.01)
            monitor.command("quit")
            if vm.wait(timeout=2) != 0:
                raise RuntimeError("QEMU failed to shut down")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=2)
    if trace.stat().st_size > 4096:
        raise ValueError("Excessive MMIO trace")
    return regs, trace.read_text()


def _set_control(bit):
    return f"    mrs x10, sctlr_el1\n    orr x10, x10, #{1 << bit:#x}\n    msr sctlr_el1, x10"


# Inject only guest register state in the disposable QEMU EL2 trampoline.
# Both the diagnostic and the real reader keep their production entry code.
CPU_FAULTS = {
    "wrong_cpu": (2, "    msr vpidr_el2, xzr"),
    "wrong_cluster": (2, "    mov x10, #0x100\n    msr vmpidr_el2, x10"),
    "high_vectors": (3, _set_control(13)),
    "thumb_vectors": (3, _set_control(30)),
    "big_endian_vectors": (3, _set_control(25)),
    "data_cache_on": (3, _set_control(2)),
}


def make_stub(folder, before_eret=""):
    source = (ROOT / "qemu/entry32.rs").read_text()
    if source.count("    eret") != 1:
        raise ValueError("Unexpected EL2 test harness")
    path = folder / "stub.rs"
    path.write_text(source.replace("    eret", before_eret + "\n    eret"))
    stub = folder / "stub"
    compile_arm(path, stub, ROOT / "qemu/entry32.ld", "aarch64-unknown-none")
    return stub


def trial(folder, qemu, stub, image, dtb, expected, *, control=False, hang=False):
    regs, trace = observe(qemu, stub, image, dtb, folder / "mmio.log", hang=hang)
    check_trace(trace, control=control)
    if regs.get("R00") != expected:
        raise ValueError(f"Unexpected diagnostic status {regs.get('R00')}, expected {expected}")
    if expected == 10:
        # ARM's exception link register points just beyond the trapping instruction.
        pc = regs["R03"] - 4
        data = image.read_bytes()
        code = audit_probe(data)["segments"][0]
        if (regs["R01"] & 31 != 0x1b or regs["R02"] & 31 != 0x13 or regs["R04"] != TOP
                or not ENTRY <= pc <= code["end"] - 4 or pc % 4
                or struct.unpack_from("<I", data, code["offset"] + pc - ENTRY)[0] != 0xe7f000f0):
            raise ValueError("Missing undefined-instruction exception evidence")
    elif regs.get("R13") != (0 if 1 <= expected <= 6 else TOP):
        raise ValueError("Unexpected diagnostic stack pointer")
    result = dict(status="timeout" if hang else "fault" if expected == 10 else
                  "rejected" if expected else "completed", code=expected, stack_pointer=regs["R13"],
                  mmio_reads=trace.count("memory_region_ops_read"),
                  mmio_writes=trace.count("memory_region_ops_write"))
    if hang:
        result.update(wait_ms=regs["wait_ms"], terminal_marker=False)
    if expected == 10:
        result.update(fault_pc=pc, exception_mode="UND", previous_mode="SVC")
    return result


def run(folder, qemu, dtb):
    """Build and exercise the isolated probe, returning only bounded JSON-ready evidence."""
    folder = Path(folder)
    dtb = Path(dtb)
    if dtb.is_symlink() or not dtb.is_file() or not 40 <= dtb.stat().st_size <= 0x80000:
        raise ValueError("Expected a captured AO5 device tree")
    raw = dtb.read_bytes()
    if not 40 <= len(raw) <= 0x80000 or struct.unpack_from(">II", raw) != (0xd00dfeed, len(raw)):
        raise ValueError("Invalid capture header")
    work = folder / "isolated-entry"
    work.mkdir(mode=0o700)
    valid = work / "ao5.dtb"
    valid.write_bytes(raw)
    audit, paths, cases = {}, {}, {}
    for name, cfg in [("normal", None), ("fault", "entry_fault"), ("timeout", "entry_hang")]:
        image = work / (name + ".elf")
        compile_arm(ROOT / "qemu/entry_probe.rs", image, ROOT / "qemu/entry_probe.ld",
                    "armv7a-none-eabi", cfg=cfg)
        audit[name] = audit_probe(image.read_bytes())
        paths[name] = image
    if len({a["sha256"] for a in audit.values()}) != len(audit):
        raise ValueError("Expected distinct compiled fault, timeout and normal probes")
    stub = make_stub(work)
    scenarios = {"control": 0, "success": 0, "bad_argument": 4, "bad_header": 6,
                 "bad_tree": 7, "fault": 10, "timeout": 0}
    scenarios.update({k: v[0] for k, v in CPU_FAULTS.items()})
    for name, expected in scenarios.items():
        case = work / name
        case.mkdir()
        harness, tree = stub, valid
        if name == "control":
            harness = make_stub(case, "    ldr x10, =0x11002014\n    ldr w11, [x10]")
        elif name in CPU_FAULTS:
            harness = make_stub(case, CPU_FAULTS[name][1])
        elif name == "bad_argument":
            harness = make_stub(case, "    mov w0, #1")
        elif name in ("bad_header", "bad_tree"):
            pos = 0 if name == "bad_header" else 20
            tree = case / "bad.dtb"
            tree.write_bytes(raw[:pos] + bytes(4) + raw[pos+4:])
        cases[name] = trial(case, qemu, harness, paths.get(name, paths["normal"]), tree, expected,
                            control=name == "control", hang=name == "timeout")
    return dict(diagnostic=audit["normal"], variants={k: audit[k] for k in ("fault", "timeout")},
                cases=cases, noncontrol_mmio=sum(c["mmio_reads"] + c["mmio_writes"]
                                                  for n, c in cases.items() if n != "control"),
                fault_observed=cases["fault"]["status"] == "fault",
                timeout_observed=cases["timeout"]["status"] == "timeout", hardware_ready=False)


if __name__ == "__main__":
    import tempfile
    import amaro

    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        print(json.dumps(run(Path(tmp), amaro.QEMU, amaro.LIVE_DTB), indent=2))
