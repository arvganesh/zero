// QEMU Bellatrix4 supplies a one-time AArch32 handoff. A context mismatch
// must park without touching RAM, including the result record and stack.
.syntax unified
.arch armv7-a
.arm
.section .boot,"ax"
.global _start
_start:
    mrs r3, cpsr
    ldr r4, =0x3ff
    and r3, r3, r4
    movw r4, #0x1d3           // little-endian ARM SVC, A/I/F masked
    cmp r3, r4
    bne dispatch_park
    mrc p15, 0, r3, c0, c0, 5
    lsls r3, r3, #8           // boot CPU, affinity 0
    bne dispatch_park
    mrc p15, 0, r3, c1, c0, 0
    tst r3, #5                // MMU and D-cache disabled
    bne dispatch_park
    ldr r3, =0x40000100
    cmp r0, r3
    bne dispatch_park
    ldr r3, =_start
    cmp r1, r3
    bne dispatch_park
    ldr sp, =__stack_top
    bl dispatch
    ldr r3, =0x4581f000
    ldr r4, =0x31505344
    str r4, [r3]
    str r0, [r3, #4]
    mvn r4, r0
    str r4, [r3, #8]
    dsb sy
    ldr r4, =0x21444e45
    str r4, [r3, #12]         // completion word last
    dsb sy
    cmp r0, #0
    bne dispatch_park
    mcr p15, 0, r0, c7, c5, 0 // ICIALLU after loading the new instructions
    dsb sy
    isb
    mov r1, #0
    mov r2, #0x44000000
    ldr pc, =0x46008000
    .ltorg
    .org 0x100
.global dispatch_park
dispatch_park:
    b dispatch_park

.section .dispatch_stack,"aw",%nobits
    .space 0xf000
