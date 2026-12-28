"""Exercise the pre-MMU GIC and timer handshake alone in amaro32 QEMU."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import entry_audit

STOP, READY = 0x53544F50, 0x52454144
START = "mrrc p15, 1, r4, r5, c14"
NOW = "mrrc p15, 1, r10, r11, c14"
NO_IRQ = ("cpsie i", "nop")

# Use the real vectors, IRQ handler, waits and failure path. Substitute a
# success marker for the MMU handoff, which needs the full scheduler's tables.
HARNESS = """
#![no_std]
#![no_main]
core::arch::global_asm!(r#"
.syntax unified
.arch armv7-a
.arm
.section .boot,"ax"
.global _start
_start:
    cpsid aif
    adr r3, vectors
    mcr p15, 0, r3, c12, c0, 0
    isb
    b enter
fault:
    b park
%s
startup_ready:
    ldr r12, =0x52454144
    b park
    .ltorg
.section .probe_stack,"aw",%%nobits
    .space 16384
"#, ram_shelf = const 1);
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! { loop {} }
"""


class StartupWait(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.stub = entry_audit.make_stub(cls.root)
        asm = Path("src/bin/switch32.S").read_text()
        cls.handshake = asm[asm.index("park:"):asm.index("startup_ready:")]

    def trial(self, code, *edits):
        asm = self.handshake
        for before, after in edits:
            self.assertEqual(asm.count(before), 1, before)
            asm = asm.replace(before, after)
        source, image = self.root / "wait.rs", self.root / "wait.elf"
        source.write_text(HARNESS % asm)
        entry_audit.compile_arm(source, image, "qemu/entry_probe.ld", "armv7a-none-eabi")
        trace = self.root / (self._testMethodName + ".log")
        # 64 virtual ns per instruction puts the 100 ms deadline inside the
        # poll budget regardless of the host's speed when we mask IRQs.
        args = [amaro.QEMU, "-M", "amaro32", "-accel", "tcg", "-nodefaults", "-no-reboot",
                "-icount", "shift=6,sleep=off",
                "-display", "none", "-serial", "null", "-nic", "none", "-kernel", self.stub,
                "-device", f"loader,file={str(image).replace(',', ',,')}", "-qmp", "stdio",
                "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
            try:
                monitor = entry_audit.Monitor(vm)
                self.assertEqual(monitor.command("query-block"), [])
                while True:
                    regs = {k: int(v, 16) for k, v in re.findall(r"(R\d\d)=([\da-fA-F]+)", monitor.regs())}
                    if regs.get("R12") in (STOP, READY):
                        break
                    if trace.exists():
                        self.assertLess(trace.stat().st_size, 4 << 20)
                    time.sleep(.005)
                self.assertEqual(regs["R12"], STOP if code else READY)
                self.assertEqual(regs["R08"], code or 27)
                if not code:
                    self.assertEqual(regs["R07"], 1)
                monitor.command("quit")
                self.assertEqual(vm.wait(timeout=2), 0)
            finally:
                if vm.poll() is None:
                    vm.kill()
        lines = trace.read_text().splitlines()
        self.assertTrue(lines)
        for line in lines:
            # Only the distributor and CPU0 redistributor may be touched.
            self.assertRegex(line, r" addr 0x0*c0[089][0-9a-f]{4} ")

    def test_timer_irq(self):
        self.trial(0)

    def test_redistributor_asleep(self):
        self.trial(9, ("tst r2, #4", "orr r2, r2, #4\n    tst r2, #4"))

    def test_frozen_counter(self):
        self.trial(11, NO_IRQ, (NOW, "mov r10, r4\n    mov r11, r5"))

    def test_missing_irq(self):
        self.trial(10, NO_IRQ)

    def rollover(self, ticks, reason):
        # 0x00000000_ffffffff + ticks crosses the low word boundary.
        self.trial(reason, NO_IRQ, (START, "mvn r4, #0\n    mov r5, #0"),
                   (NOW, f"ldr r10, ={ticks - 1}\n    mov r11, #1"))

    def test_just_before_deadline(self):
        self.rollover(1_299_999, 11)

    def test_exact_deadline(self):
        self.rollover(1_300_000, 10)

    def test_unexpected_irq(self):
        self.trial(12, ("cmp r8, #27", "mov r8, #28\n    cmp r8, #27"))


if __name__ == "__main__":
    unittest.main()
