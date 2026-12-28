#![no_std]
#![no_main]
//! QEMU-only EL2 trampoline. The actual ARM32 kernel is a separate ELF.
core::arch::global_asm!(
    r#"
    .section .text.entry,"ax"
    .global _start
_start:
    mrs x9, CurrentEL
    cmp x9, #8
    b.ne 1f
    msr hcr_el2, xzr             // EL1 uses AArch32, no stage 2
    msr cptr_el2, xzr
    msr cntvoff_el2, xzr
    mov x9, #3
    msr cnthctl_el2, x9
    mov x9, #0x1d3               // ARM SVC, A/I/F masked
    msr spsr_el2, x9
    mov x9, #0x40000000
    add x9, x9, #8, lsl #12
    msr elr_el2, x9
    mov w0, wzr
    mov w1, wzr                 // Amaro 5.20.3 U-Boot in QEMU
    mov w2, #0x44000000          // AO5 DTB address from the FIT
    isb
    eret
1:  wfe
    b 1b
"#
);

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop();
    }
}
