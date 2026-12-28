#![no_std]
#![no_main]
//! Callable ARM32 startup check with a synthetic, single-core QEMU caller.
//! The caller owns this image and stack. There is no physical boot interface.
#[path = "../src/bin/ao5_fdt.rs"]
mod ao5_fdt;
#[path = "../src/bin/entry_check.rs"]
mod entry_check;
#[path = "../src/bin/fdt.rs"]
mod fdt;

core::arch::global_asm!(
    include_str!("../src/bin/entry_guard.S"),
    r#"
    // A trusted ARM SVC caller already owns the fixed, aligned test stack.
    // Save the eight AAPCS callee registers, its VBAR and return address.
    // This entry is deliberately separate from the kernel's reset ABI.
zero_check:
    mrc p15, 0, r3, c12, c0, 0
    push {{r3-r11,lr}}
    b _start

entry_rejected:
    mov r0, r8
    pop {{r3-r11,pc}}

entry_accepted:
    adr r3, check_vectors
    mcr p15, 0, r3, c12, c0, 0
    isb
    .if {inject}
    // Only the middle call uses the alternate DT-only machine number.
    // Exercise the unwind with an active frame and clobbered registers.
    cmp r1, #0
    beq 1f
    push {{r0-r3}}
    mov r9, #0
    mov r10, #0
    udf #0
after_injection:
    b lost
1:
    .endif
    mov r0, r2
    mov r1, r5
    bl verify_handoff
restore:
    ldr r3, [sp]
    mcr p15, 0, r3, c12, c0, 0
    isb
    pop {{r3-r11,pc}}

    .balign 32
check_vectors:
    b lost
    b check_undefined
    b lost
    b lost
    b lost
    b lost
    b lost
    b lost
check_undefined:
    .if {inject}
    adr r0, after_injection
    cmp lr, r0
    bne lost
    .else
    b lost
    .endif
    mov r0, #10
    // Only unwind an undefined instruction taken from this ARM SVC call.
    // Restore CPSR and the SVC bank before accessing the saved frame.
    mrs r1, spsr
    and r1, r1, #63
    cmp r1, #0x13
    bne lost
    adr lr, unwind
    movs pc, lr
unwind:
    ldr sp, =__stack_top
    sub sp, sp, #40
    b restore
    .ltorg

    .section .caller,"ax"
    .global test_caller
test_caller:
    .if {sleep}
    // No stack, memory or I/O. The trial never signals that it started.
1:  wfi
    b 1b
    .endif
    ldr sp, =__stack_top
    mov r4, #44
    mov r5, #55
    mov r6, #66
    mov r7, #77
    mov r8, #88
    adr r10, caller_vectors
    mcr p15, 0, r10, c12, c0, 0
    isb
    mrs r9, cpsr
    mrc p15, 0, r11, c1, c0, 0

    // First use a bad argument. Resume here, check context, then try both
    // accepted r1 conventions on the same CPU without any host reset.
    mov r0, #1
    mov r1, #0
    mov r2, #0x44000000
    bl zero_check
    bl check_context
    cmp r0, #4
    cmpeq r4, #44
    cmpeq r5, #55
    bne lost
    mov r4, r0

    mov r0, #0
    mvn r1, #0
    mov r2, #0x44000000
    bl zero_check
    bl check_context
    cmp r4, #4
    cmpeq r5, #55
    bne lost
    mov r5, r0

    mov r0, #0
    mov r1, #0
    mov r2, #0x44000000
    bl zero_check
    bl check_context
    .if {chain}
    // The simulated caller can continue into its existing RAM reader only
    // after the expected fault AND an independent clean check. Leave the
    // observed return codes on our own stack for the supervisor.
    cmp r4, #4
    cmpeq r5, #10
    cmpeq r0, #0
    bne parked
    ldr r12, =0x52544e33
    push {{r0,r4,r5,r12}}
    dsb sy
    .if {spin}
1:  b 1b
    .endif
    mov r1, #0
    mov r2, #0x44000000
    ldr pc, =0x40008000
    .endif
parked:
    ldr r12, =0x52544e33
2:  wfe
    b 2b

check_context:
    ldr r3, =__stack_top
    cmp sp, r3
    cmpeq r6, #66
    cmpeq r7, #77
    cmpeq r8, #88
    bne lost
    mrs r3, cpsr
    eor r3, r3, r9
    tst r3, #0xff
    bne lost
    tst r3, #0x300
    bne lost
    adr r3, caller_vectors
    cmp r3, r10
    mrc p15, 0, r3, c12, c0, 0
    cmpeq r3, r10
    mrc p15, 0, r3, c1, c0, 0
    cmpeq r3, r11
    bne lost
    bx lr
    .balign 32
caller_vectors:
    .rept 8
    b lost
    .endr
lost:
    ldr r12, =0x4c4f5354
3:  wfe
    b 3b
    .ltorg
    .section .probe_stack,"aw",%nobits
    .space 16384
"#,
    inject = const cfg!(any(return_fault, return_reader, trial_spin)) as u8,
    chain = const cfg!(any(return_reader, trial_spin)) as u8,
    sleep = const cfg!(trial_sleep) as u8,
    spin = const cfg!(trial_spin) as u8,
);

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // A panic is terminal. The simulator treats this as a failed trial.
    unsafe { core::arch::asm!("b lost", options(noreturn)) }
}
