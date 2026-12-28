// Common Zero AO5 entry. Only read CPU state and the bounded DTB header
// before the caller sets up its stack or writes any memory or devices.
// On rejection r8 identifies the failed check. On success r5 = DTB size.
.syntax unified
.arch armv7-a
.arch_extension sec
.arm
.section .boot,"ax"
.global _start
_start:
    mov r8, #1
    mrs r3, cpsr
    and r4, r3, #0xdf
    cmp r4, #0xd3             // SVC, IRQ/FIQ masked
    bne entry_rejected
    tst r3, #0x200            // little endian
    bne entry_rejected
    mov r8, #2
    mrc p15, 0, r3, c0, c0, 5
    lsls r3, r3, #8           // Aff2:Aff1:Aff0 all zero on the boot CPU
    bne entry_rejected
    mrc p15, 0, r3, c0, c0, 0 // MIDR: ARM Cortex-A53, any variant/revision
    ldr r4, =0xff00fff0
    and r3, r3, r4
    ldr r4, =0x4100d030
    cmp r3, r4
    bne entry_rejected
    mrc p15, 0, r3, c0, c1, 4 // ID_MMFR0.VMSA: require long descriptors
    and r3, r3, #15
    cmp r3, #5
    blo entry_rejected
    mov r8, #3
    mrc p15, 0, r3, c1, c0, 0
    // Zero installs its own VBAR with ARM-state, little-endian vectors.
    // Reject inherited high vectors, Thumb or big-endian exception entry.
    ldr r4, =0x42002005        // SCTLR.TE, EE, V, C and M must be clear
    tst r3, r4
    bne entry_rejected
    mov r8, #4
    cmp r0, #0
    bne entry_rejected
    // Amaro 5.20.3 U-Boot in QEMU passes 0. Also accept the DT-only
    // convention (~0). Both still require the full AO5 tree validation.
    cmp r1, #0
    cmnne r1, #1
    bne entry_rejected
    mov r8, #5
    cmp r2, #0x44000000
    bne entry_rejected
    mov r8, #6
    ldr r3, [r2]
    ldr r4, =0xedfe0dd0
    cmp r3, r4
    bne entry_rejected
    ldr r5, [r2, #4]
    rev r5, r5
    cmp r5, #40
    blo entry_rejected
    cmp r5, #0x80000
    bhi entry_rejected
    b entry_accepted
    .ltorg
