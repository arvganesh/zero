"""Bounded, diskless watchdog rehearsal for the simulated AO5 entry probe."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qemu.entry_audit import FINISHED, TOP, WAITING, Monitor as EntryMonitor, audit_probe, compile_arm
from qemu.inspect_ao5 import reservations

QEMU_DIR = Path(__file__).resolve().parent
BUDGET_NS = 20_000_000
RESET_LIMIT = 2

# Insert a test-only busy hang after the normal ARM32 probe and before
# completion. This word in the gap between the two ELFs survives QEMU
# system_reset. The adjacent loader word selects how many boots to stall.
CALL = "    bl verify_handoff"
INJECT = f"""{CALL}
    cmp r0, #0
    bne probe_finished
    ldr r9, =0x40007000
    ldr r10, [r9]
    add r10, r10, #1
    str r10, [r9]
    ldr r11, [r9, #4]
    cmp r10, r11
    bhi probe_finished
    ldr r12, ={WAITING:#x}
3:  b 3b"""


class Monitor(EntryMonitor):
    def reset(self):
        self.command("stop")
        expected = self.resets + 1
        self.command("system_reset")
        while self.resets < expected:
            self.command("query-status")
        if self.resets != expected or self.command("query-status")["running"]:
            raise RuntimeError("Unexpected reset count or run state")
        # A stale ARM32 hang marker cannot count as evidence of a new boot.
        initial = self.regs()
        if not (re.search(r"\bPC=0*40000000\b", initial)
                and re.search(r"\bX12=0+\b", initial)):
            raise RuntimeError("CPU did not return to the initial trampoline")


def trial(args, hangs):
    with subprocess.Popen([*args, "-device", f"loader,addr=0x40007004,data={hangs},data-len=4"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
        try:
            monitor = Monitor(vm)
            if monitor.command("query-block"):
                raise RuntimeError("Unexpected storage attached to the rehearsal")
            generations, expirations = [], 0
            while True:
                start = monitor.command("query-replay")["icount"]
                monitor.command("cont")
                while True:
                    elapsed = monitor.command("query-replay")["icount"] - start
                    regs = {k: int(v, 16) for k, v in re.findall(r"(R\d\d)=([0-9a-fA-F]+)", monitor.regs())}
                    if regs.get("R12") == FINISHED:
                        elapsed = monitor.command("query-replay")["icount"] - start
                        break
                    if elapsed >= BUDGET_NS:
                        break
                    time.sleep(.001)
                attempt = len(generations) + 1
                if (regs.get("R00") != 0 or regs.get("R13") != TOP
                        or regs.get("R10") != attempt or regs.get("R11") != hangs):
                    raise RuntimeError("Missing successful probe or fresh boot generation")
                generations.append(attempt)
                if regs.get("R12") == FINISHED and elapsed < BUDGET_NS:
                    outcome = "recovered" if monitor.resets else "completed"
                    break
                if regs.get("R12") != WAITING or elapsed < BUDGET_NS:
                    raise RuntimeError("Invalid watchdog deadline or guest marker")
                expirations += 1
                if monitor.resets >= RESET_LIMIT:
                    monitor.command("stop")
                    if monitor.command("query-status")["running"]:
                        raise RuntimeError("Exhausted guest is still running")
                    outcome = "retry_limit"
                    break
                monitor.reset()
            monitor.command("quit")
            if vm.wait(timeout=2) != 0:
                raise RuntimeError("QEMU shutdown failed")
            if len(generations) != monitor.resets + 1 or expirations != hangs:
                raise RuntimeError("Unexpected watchdog recovery sequence")
            return dict(outcome=outcome, resets=monitor.resets, expirations=expirations,
                        generations=generations)
        finally:
            if vm.poll() is None:
                vm.kill()


def run(folder, qemu, dtb):
    """Build a disposable probe and run three fresh, storage-free VMs."""
    dtb = Path(dtb)
    if not dtb.is_file() or not 40 <= dtb.stat().st_size <= 0x80000:
        raise ValueError("Expected a bounded local device tree")
    list(reservations(dtb.read_bytes()))
    stub, image, source = (Path(folder) / name for name in ("setup.elf", "watch.elf", "watch.rs"))
    if any(p.exists() or p.is_symlink() for p in (stub, image, source)):
        raise ValueError("Expected a fresh watchdog workspace")
    probe = (QEMU_DIR / "entry_probe.rs").read_text()
    if probe.count(CALL) != 1:
        raise ValueError("Unexpected entry probe layout")
    src = str(QEMU_DIR.parent / "src/bin").replace("\\", "\\\\").replace('"', '\\"')
    source.write_text(probe.replace("../src/bin/", src + "/").replace(CALL, INJECT))
    compile_arm(QEMU_DIR / "entry32.rs", stub, QEMU_DIR / "entry32.ld", "aarch64-unknown-none")
    compile_arm(source, image, QEMU_DIR / "entry_probe.ld", "armv7a-none-eabi")
    audit_probe(image.read_bytes())
    args = [qemu, "-M", "amaro32", "-accel", "tcg", "-icount", "shift=0,sleep=off", "-S",
            "-nodefaults", "-display", "none", "-serial", "null", "-nic", "none", "-qmp", "stdio",
            "-kernel", stub, "-device", "loader,file=" + str(image).replace(",", ",,"),
            "-device", "loader,file=" + str(dtb).replace(",", ",,") + ",addr=0x44000000,force-raw=on"]
    return dict(scope="qemu-only", virtual_budget_ns=BUDGET_NS, reset_limit=RESET_LIMIT,
                healthy=trial(args, 0), transient=trial(args, 1), persistent=trial(args, RESET_LIMIT + 1))


if __name__ == "__main__":
    import amaro
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory), amaro.QEMU, amaro.LIVE_DTB), indent=2))
