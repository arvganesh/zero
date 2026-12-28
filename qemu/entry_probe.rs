#![no_std]
#![no_main]
//! CPU and device tree exercise only. QEMU observes the result in registers.
#[path = "../src/bin/ao5_fdt.rs"]
mod ao5_fdt;
#[path = "../src/bin/entry_check.rs"]
mod entry_check;
#[path = "../src/bin/fdt.rs"]
mod fdt;

core::arch::global_asm!(
    include_str!("../src/bin/entry_guard.S"),
    r#"
entry_rejected:
    mov r0, r8
    b probe_finished
entry_accepted:
    ldr sp, =__stack_top
    mov r0, r2
    mov r1, r5
    bl verify_handoff
    // Only the two separate QEMU audit variants inject a failure.
    cmp r0, #0
    bne probe_finished
    .if {hang}
    ldr r12, =0x48414e47
2:  wfe
    b 2b
    .endif
    .if {fault}
    mov r4, sp
    adr r3, probe_vectors
    mcr p15, 0, r3, c12, c0, 0
    isb
    udf #0
    b probe_unexpected
    .balign 32
probe_vectors:
    b probe_unexpected
    b probe_undefined
    .rept 6
    b probe_unexpected
    .endr
probe_unexpected:
    mov r0, #11
    b probe_finished
probe_undefined:
    // No stack or memory accesses in the undefined-instruction handler.
    mrs r1, cpsr
    mrs r2, spsr
    mov r3, lr
    mov r0, #10
    .endif
probe_finished:
    ldr r12, =0x494e4b31
1:  wfe
    b 1b
    .ltorg
    .section .probe_stack,"aw",%nobits
    .space 16384
"#,
    hang = const cfg!(entry_hang) as u8,
    fault = const cfg!(entry_fault) as u8
);

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // SAFETY: terminal result, never returns into Rust.
    unsafe { core::arch::asm!("mov r0, #9", "b probe_finished", options(noreturn)) }
}
