.section .boot,"ax"
.global _start
_start:
    mrs x9, CurrentEL
    cmp x9, #4
    b.ne park
    mrs x9, mpidr_el1
    tst x9, #0xffffff
    b.ne park
    msr daifset, #0xf
    msr spsel, #1
    ldr x9, =__bss_start
    ldr x10, =__bss_end
1:  cmp x9, x10
    b.hs 2f
    stp xzr, xzr, [x9], #16
    b 1b
2:
    mov x0, #0x40400000
    mov sp, x0
    adr x0, vectors
    msr vbar_el1, x0
    mov x0, #0x300000
    msr cpacr_el1, x0
    mov x0, #3
    msr cntkctl_el1, x0
    isb
    bl boot
park:
    wfe
    b park

.global enter
enter:
    msr tpidr_el1, x0
    ldr x1, [x0,#8]
    msr ttbr0_el1, x1
    mov x1, #0x04ff
    msr mair_el1, x1
    // 39 bit VA, 4K granule, inner shareable, WB, disable TTBR1
    ldr x1, =0x803519
    msr tcr_el1, x1
    dsb sy
    isb
    mrs x1, sctlr_el1
    orr x1, x1, #1
    orr x1, x1, #4
    orr x1, x1, #0x1000
    msr sctlr_el1, x1
    isb
    // Ask the active MMU to translate as an unprivileged task. PAR.F must
    // agree with each access policy before either task starts.
    .macro check op, addr, expected_fault
        mov x3, #\addr
        at \op, x3
        isb
        mrs x4, par_el1
        and x4,x4,#1
        cmp x4,#\expected_fault
        b.ne fault
    .endm
    check s1e0w, 0x40800000, 0
    check s1e0r, 0x40600000, 1
    check s1e0r, 0x40200000, 1
    ldr x2, [x0]
    ldr x2, [x2,#8]
    msr ttbr0_el1,x2
    isb
    check s1e0r, 0x40800000, 0
    check s1e0w, 0x40800000, 1
    check s1e0r, 0x40400000, 1
    check s1e0r, 0x40200000, 1
    ldr x2, [x0,#8]
    msr ttbr0_el1,x2
    isb
    mov x0, xzr
    b restore
    .ltorg

.balign 2048
vectors:
.rept 8
    b fault
    .balign 128
.endr
    b sync_lower
    .balign 128
.rept 7
    b fault
    .balign 128
.endr

sync_lower:
    stp x1,x2,[sp,#-16]!
    mrs x1, esr_el1
    lsr x2,x1,#26
    cmp x2,#0x15
    b.ne fault
    and x1,x1,#0xffff
    cbz x1,switch
    // Only the reader task (ASID 1) can log or shut down.
    mrs x2,ttbr0_el1
    lsr x2,x2,#48
    cmp x2,#1
    b.ne fault
    .if {amaro}
    cmp x1,#3
    b.ne 2f
    ldr x1, ={uart}
    ldr w2,[x1,#20]
    mov w0,wzr
    tbz w2,#0,3f
    ldr w0,[x1]
3:  add sp,sp,#16
    eret
2:
    .endif
    cmp x1,#2
    b.eq shutdown
    cmp x1,#1
    b.ne fault
    ldr x1, ={uart}
    .if {amaro}
1:  ldr w2,[x1,#20] // 8250 LSR, regshift 2
    tbz w2,#5,1b
    str w0,[x1]
    .else
    strb w0,[x1]
    .endif
    add sp,sp,#16
    eret

switch:
    mrs x1,tpidr_el1
    str x3,[x1,#80]
    ldp x2,x3,[sp],#16
    stp x2,x3,[x1,#64]
    .irp n,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30
        str x\n,[x1,#(56+8*\n)]
    .endr
    .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        str q\n,[x1,#(304+16*\n)]
    .endr
    mrs x2,elr_el1
    mrs x3,sp_el0
    stp x2,x3,[x1,#16]
    mrs x2,spsr_el1
    mrs x3,fpcr
    stp x2,x3,[x1,#32]
    mrs x2,fpsr
    str x2,[x1,#48]
    ldr x1,[x1]
    msr tpidr_el1,x1
    ldr x2,[x1,#8]
    dsb ish
    msr ttbr0_el1,x2
    isb
restore:
    mrs x1,tpidr_el1
    ldp x2,x3,[x1,#16]
    msr elr_el1,x2
    msr sp_el0,x3
    ldp x2,x3,[x1,#32]
    msr spsr_el1,x2
    msr fpcr,x3
    ldr x2,[x1,#48]
    msr fpsr,x2
    .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
        ldr q\n,[x1,#(304+16*\n)]
    .endr
    .irp n,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30
        ldr x\n,[x1,#(56+8*\n)]
    .endr
    ldp x1,x2,[x1,#64]
    eret
fault:
    ldr x1, ={uart}
    mov x2,#33
    strb w2,[x1]
shutdown:
    ldr x0,=0x84000008
    .if {amaro}
    smc #0
    .else
    hvc #0
    .endif
    b .
