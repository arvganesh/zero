    .section .text.reset,"ax"
    .global _start
_start:
    msr daifset, #15
    mrs x9, CurrentEL
    cmp x9, #8
    b.ne park
    mrs x9, mpidr_el1
    tst x9, #255
    b.ne park
    mov x9, #0x45810000
    add sp, x9, #12, lsl #12
    msr cptr_el2, xzr
    isb
    bl restore_reader
    cbz x0, park
    dsb sy
    ic iallu
    dsb sy
    isb
    msr hcr_el2, xzr
    msr cntvoff_el2, xzr
    mov x9, #3
    msr cnthctl_el2, x9
    mov x9, #0x1d3
    msr spsr_el2, x9
    msr elr_el2, x0
    mov w0, wzr
    mov w1, wzr
    mov w2, #0x44000000
    isb
    eret
park:
    wfe
    b park
