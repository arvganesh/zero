.section .boot,"ax"
.global _start
_start:
    msr daifset, #15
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
.balign 2048
vectors:
.rept 16
    b fault
    .balign 128
.endr
fault:
    mov x1,#0x09000000
    mov x2,#33
    strb w2,[x1]
    ldr x0,=0x84000008
    hvc #0
    b .
