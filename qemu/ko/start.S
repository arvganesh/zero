// QEMU only. Launch the reader service before the ARM32 kernel enables SPIs.
.section .text.reset,"ax"
start_service:
    mov x5, #0x50000000
    stp xzr, xzr, [x5]
    stp xzr, xzr, [x5, #16]
    dsb sy
    mov x0, #0xc4000000
    add x0, x0, #3
    mov x1, #1
    adr x2, linux
    mov x3, #0
    smc #0
    cbnz x0, service_failed
    mov x5, #0x50000000
    mrs x6, cntpct_el0
    ldr x7, =390000000
    add x6, x6, x7
2:  ldar w1, [x5]
    cbnz w1, service_ready
    mrs x7, cntpct_el0
    cmp x7, x6
    b.lo 2b
service_failed:
    ldr x10, =0x11002000
    mov w0, #33
    str w0, [x10]
    mov x0, #0x84000000
    add x0, x0, #8
    smc #0
    b service_failed
service_ready:
    // Linux uses only its banked timer. Route the board peripherals to InkLab.
    ldr x5, =0x0c006000
    mov x6, #32
3:  str xzr, [x5, x6, lsl #3]
    add x6, x6, #1
    cmp x6, #224
    b.lo 3b
    dsb sy
    ret
linux:
    msr daifset, #15
    mov x0, #0x64000000
    mov x1, #0
    mov x2, #0
    mov x3, #0
    mov x4, #0x60000000
    br x4
