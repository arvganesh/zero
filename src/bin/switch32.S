// entry_guard.S checks CPU state, arguments and DTB bounds first.
// Only the linked image and work buffers move. The shelf, DTB and
// device registers keep their board addresses.
.equ ram_delta, {ram_delta}
.equ kernel_sp, 0x40400000 + ram_delta
entry_rejected:
    // Avoid even a diagnostic UART write on an untrusted board layout.
    mov r0, r8
    ldr r12, =0x5a455252        // ZERR, observed via the emulator monitor
    b park
entry_accepted:
    cpsid aif
    ldr sp, =kernel_sp
    // The loader must supply scratch space at the top of the kernel stack.
    // No BSS, exception vectors or peripheral setup until the tree is accepted.
    mov r0, r2
    mov r1, r5
    bl verify_handoff
    cmp r0, #0
    movne r8, r0
    bne entry_rejected
    // The loader now owns this kernel RAM. Clear any previous warm-boot
    // report only after the entire handoff has passed validation.
    ldr r3, =__zero_fault_record
    mov r4, #0
    str r4, [r3]
    str r4, [r3, #4]
    str r4, [r3, #8]
    str r4, [r3, #12]
    dsb sy
    adr r3, vectors
    mcr p15, 0, r3, c12, c0, 0
    mov r3, #3
    mcr p15, 0, r3, c14, c1, 0
    isb
    ldr r3, =__bss_start
    ldr r4, =__bss_end
    mov r5, #0
1:  cmp r3, r4
    strlo r5, [r3], #4
    blo 1b
    bl boot
park:
    wfe
    b park

.balign 32
vectors:
    b fault
    b fault
    b fault
    b fault
    b fault
    b fault
    b timer_irq
    b fault

// Only enabled during the pre-MMU one-shot test. r7 carries the result,
// r8 and r9 are scratch in the interrupted loop. No IRQ stack is needed.
timer_irq:
    mrc p15, 0, r8, c12, c12, 0  // ICC_IAR1
    cmp r8, #27
    movne r8, #12                // unexpected interrupt in the self-test
    bne timer_failed
    mov r9, #0
    mcr p15, 0, r9, c14, c3, 1   // CNTV_CTL
    isb
    mcr p15, 0, r8, c12, c12, 1  // ICC_EOIR1
    mov r7, #1
    subs pc, lr, #4

// Report startup failures through registers only. Do not enter the runtime
// or assume that the UART, storage, display or even the clock is usable.
timer_failed:
    mov r2, #0
    mcr p15, 0, r2, c14, c3, 1  // disable CNTV_CTL
    isb
startup_halt:
    cpsid aif
    ldr r12, =0x53544f50         // STOP, r8 carries the reason
    b park

.global enter
enter:
    mov r6, r1
    // QEMU's single-security-state GICv3. Wake CPU0 and route the
    // virtual timer (PPI 11) and UART (SPI 24) to Group 1.
    ldr r1, =0x0c080000
    mov r2, #0
    str r2, [r1, #0x14]
    mov r12, #0x4000
1:  ldr r2, [r1, #0x14]
    tst r2, #4
    beq 2f
    subs r12, r12, #1
    bne 1b
    mov r8, #9                   // GICR_WAKER.ChildrenAsleep stuck
    b startup_halt
2:  add r1, r1, #0x10000
    mov r2, #(1 << 27)
    str r2, [r1, #0x80]
    str r2, [r1, #0x100]
    ldr r1, =0x0c000000
    .if {ram_shelf}
    mov r2, #(1 << 24)           // UART only, no assigned storage IRQ
    .else
    ldr r2, =0x01100000         // UART SPI 24 and MSDC SPI 20
    .endif
    str r2, [r1, #0x84]
    str r2, [r1, #0x184]
    // EINT controller (SPI 86) and I2C2 (SPI 117).
    mov r2, #(1 << 22)
    str r2, [r1, #0x8c]
    str r2, [r1, #0x18c]
    mov r2, #(1 << 21)
    str r2, [r1, #0x90]
    str r2, [r1, #0x190]
    // HWTCON WB, LUT release, frame completion. Affinity defaults to CPU0.
    ldr r2, =0x01801000
    str r2, [r1, #0x98]
    str r2, [r1, #0x198]
    ldr r2, [r1]
    orr r2, r2, #2
    str r2, [r1]
    dsb sy
    mov r2, #1
    mcr p15, 0, r2, c12, c12, 5  // ICC_SRE
    isb
    mcr p15, 0, r2, c12, c12, 7  // ICC_IGRPEN1
    mov r3, #255
    mcr p15, 0, r3, c4, c6, 0    // ICC_PMR
    isb
    mrrc p15, 1, r4, r5, c14     // CNTVCT start
    mov r7, #0
    movw r3, #13000              // one millisecond
    mcr p15, 0, r3, c14, c3, 0
    mcr p15, 0, r2, c14, c3, 1
    isb
    ldr r2, =1300000             // 100 ms at the validated AO5 13 MHz
    mov r12, #0x100000           // independent fallback if CNTVCT stops
    cpsie i
1:  cmp r7, #1
    beq 2f
    // Unsigned, full-width elapsed ticks. CNTV_TVAL is a signed countdown
    // and cannot reliably bound a wait when an IRQ or the clock is lost.
    mrrc p15, 1, r10, r11, c14
    subs r10, r10, r4
    sbcs r11, r11, r5
    bne 2f
    cmp r10, r2
    bhs 2f
    subs r12, r12, #1
    bne 1b
2:  cpsid i
    cmp r7, #1                   // IRQ may have arrived on the last poll
    beq startup_ready
    cmp r12, #0
    moveq r8, #11                // poll budget exhausted
    movne r8, #10                // timer IRQ missed the elapsed deadline
    b timer_failed
startup_ready:
    // LPAE TTBR0 covers 4 GiB. Per-task ASIDs, TTBR1 disabled.
    ldr r1, =0x80803500
    mcr p15, 0, r1, c2, c0, 2
    // MAIR0 slots 0, 1, 2: cached RAM, device registers, Normal-NC DMA.
    movw r1, #0x04ff
    movt r1, #0x0044
    mcr p15, 0, r1, c10, c2, 0
    isb
    ldrd r2, r3, [r0, #72]
    mcrr p15, 0, r2, r3, c2
    mov r1, #0
    dsb sy
    mcr p15, 0, r1, c8, c7, 0
    dsb sy
    isb
    mrc p15, 0, r1, c1, c0, 0
    orr r1, r1, #5
    orr r1, r1, #0x1000
    mcr p15, 0, r1, c1, c0, 0
    isb
    // ATS1CUR / ATS1CUW then PAR.F. Probe both user address spaces.
    .macro probe op, addr, expected
        ldr r4, =\addr
        mcr p15, 0, r4, c7, c8, \op
        isb
        mrc p15, 0, r4, c7, c4, 0
        and r4, r4, #1
        cmp r4, #\expected
        bne fault
    .endm
    // Verify actual user translations under the selected ASID before
    // any device transfer. PAR[63:56] is the effective memory attribute.
    // Compare the whole physical page and lower flags except NS (bit 9).
    .macro user_page op, addr, attr, flags
        ldr r2, =\addr
        mcr p15, 0, r2, c7, c8, \op
        isb
        mrrc p15, 0, r4, r5, c7
        eor r4, r4, r2
        bic r4, r4, #0x200
        cmp r4, #\flags
        cmpeq r5, #(\attr << 24)
        bne fault
    .endm
    // ATS1CPR must fault even for privileged reads of the old image,
    // private data, frame, display and touch pages in every moved ASID.
    .macro check_relocation reader=0, panel=0, input=0
        .if ram_delta
        .if {inherited}
        probe 0, 0x10006000, 1
        probe 0, 0x10008000, 1
        .if \reader
        probe 0, 0x10007000, 0
        probe 1, 0x10007000, 0
        probe 2, 0x10007000, 1
        probe 3, 0x10007000, 1
        .else
        probe 0, 0x10007000, 1
        .endif
        probe 2, 0x46000200, 0
        probe 3, 0x46000200, 1
        b 1f
        .ltorg
1:
        .endif
        .if {pmic_dma}
        // The old PMIC page must be absent under all translation tables.
        probe 0, 0x41a02000, 1
        .if \input
        probe 3, 0x10019000, 0
        probe 3, 0x11000100, 0
        probe 0, 0x10018000, 1
        probe 0, 0x1001a000, 1
        .else
        probe 0, 0x10019000, 1
        probe 0, 0x11000100, 1
        probe 0, 0x47a02000, 1
        .endif
        .endif
        .if {high_mdp}
        // WROT output is DMA-only. Both old and new windows must fault,
        // even in privileged mode. Only the panel gets MDP registers.
        .irp addr, 0x41400000, 0x417ff000, 0x47400000, 0x477ff000
        probe 0, \addr, 1
        .endr
        .irp addr, 0x15001000, 0x15007000, 0x1500a000
        .if \panel
        probe 3, \addr, 0
        .else
        probe 0, \addr, 1
        .endif
        .endr
        b 1f
        .ltorg
1:
        .endif
        .irp addr, 0x40008000, 0x40200000, 0x40800000, 0x41000000, 0x41100000, 0x41a01000
        probe 0, \addr, 1
        .endr
        probe 2, 0x40008000+ram_delta, 0
        probe 3, 0x40008000+ram_delta, 1
        probe 1, 0x40200000+ram_delta, 0
        probe 2, 0x40200000+ram_delta, 1
        // Verify Normal-NC read/write identity in the reader and deny
        // even privileged translations of these pages in peer ASIDs.
        // Only the simulator journal reader has an EL0 translation.
        .if {has_store} && \reader
        probe 2, 0x110ff000, 0
        probe 3, 0x110ff000, 0
        .else
        probe 0, 0x110ff000, 1
        .endif
        probe 0, 0x110fe000, 1
        probe 0, 0x11100000, 1
        probe 0, 0x497ff000, 1
        probe 0, 0x49808000, 1
        .irp addr, 0x49800000, 0x49801000, 0x49802000, 0x49803000, 0x49804000, 0x49805000, 0x49806000, 0x49807000
        .if \reader
        user_page 2, \addr, 0x44, 0x900
        user_page 3, \addr, 0x44, 0x900
        .else
        probe 0, \addr, 1
        .endif
        .endr
        .endif
    .endm
    check_relocation 1
    .if {ram_shelf}
    // Check user read/write translations for each 2 MiB block, and
    // the unmapped pages on both sides. These probes do not write RAM.
    probe 2, 0x47fff000, 1
    .irp addr, 0x48000000, 0x48200000, 0x48400000, 0x48600000, 0x48800000, 0x48a00000, 0x48c00000, 0x48e00000, 0x48fff000
    probe 2, \addr, 0
    probe 3, \addr, 1
    .endr
    probe 2, 0x49000000, 1
    .endif
    .if {has_usb}
    .macro no_usb
        .irp addr, 0x11211000, 0x11212000, 0x11213000, 0x41c00000+ram_delta, 0x41dff000+ram_delta, 0x42000000, 0x4200f000
        probe 2, \addr, 1
        .endr
    .endm
    .macro no_shelves
    .if {has_cable}
        probe 2, 0x42011000, 1
    .endif
        .irp addr, 0x48000000, 0x48fff000, 0x4a000000, 0x4afff000
        probe 2, \addr, 1
        .endr
    .endm
    .macro append_bank deny_write
        probe 2, 0x49fff000, 1
        .irp addr, 0x4a000000, 0x4a200000, 0x4a400000, 0x4a600000, 0x4a800000, 0x4aa00000, 0x4ac00000, 0x4ae00000, 0x4afff000
        probe 2, \addr, 0
        probe 3, \addr, \deny_write
        .endr
        probe 2, 0x4b000000, 1
    .endm
    no_usb
    append_bank 1
    .macro connector
    .if {has_cable}
        probe 2, 0x11007000, 1
        probe 2, 0x11000000, 1
        user_page 2, 0x42011000, 0x44, 0x900
        probe 3, 0x42011000, 1
        probe 2, 0x42010000, 1
        probe 2, 0x42012000, 1
    .endif
    .endm
    connector
    .endif
    probe 3, 0x40800000+ram_delta, 0
    probe 2, 0x40600000+ram_delta, 1
    probe 2, 0x40200000+ram_delta, 1
    probe 2, {uart}, 1
    probe 3, 0x090c0000, 1
    probe 3, 0x11230000, 1
    probe 1, 0x11230000, 1
    probe 3, 0x11000180, 1
    probe 3, 0x1001e000, 1
    probe 3, 0x1000b000, 1
    probe 1, 0x1001e000, 1
    probe 3, 0x1400d000, 1
    probe 1, 0x1400d000, 1
    probe 3, 0x41000000+ram_delta, 1
    probe 1, 0x41000000+ram_delta, 1
    probe 2, 0x41a01000+ram_delta, 1
    probe 2, 0x41a02000+ram_delta, 1
    ldrd r2, r3, [r6, #72]
    mcrr p15, 0, r2, r3, c2
    isb
    check_relocation
    .if {ram_shelf}
    probe 2, 0x48000000, 1
    .endif
    probe 2, 0x40800000+ram_delta, 0
    probe 2, 0x40fff000+ram_delta, 1
    probe 3, 0x40800000+ram_delta, 1
    probe 2, 0x40400000+ram_delta, 1
    probe 2, 0x40200000+ram_delta, 1
    probe 2, {uart}, 1
    probe 2, 0x090c0000, 1
    probe 1, 0x1001e000, 1
    probe 1, 0x11230000, 1
    probe 1, 0x11000180, 1
    probe 1, 0x1000b000, 1
    probe 1, 0x1400d000, 1
    probe 1, 0x41000000+ram_delta, 1
    probe 2, 0x41a01000+ram_delta, 1
    probe 2, 0x41a02000+ram_delta, 1
    .if {has_cable}
    probe 2, 0x11007000, 1
    probe 2, 0x11000000, 1
    .endif
    .if {has_usb}
    no_usb
    no_shelves
    .endif
    .if {has_usb} || ram_delta
    b 1f
    .ltorg
1:
    .endif

    add r7, r6, #{task_bytes}
    ldrd r2, r3, [r7, #72]
    mcrr p15, 0, r2, r3, c2
    isb
    check_relocation 0, 1
    user_page 2, 0x40800000+ram_delta, 0xff, 0x980
    probe 3, 0x40800000+ram_delta, 1
    .irp addr, 0x41000000+ram_delta, 0x411ff000+ram_delta, 0x41200000+ram_delta, 0x413ff000+ram_delta
    user_page 3, \addr, 0x44, 0x900
    .endr
    probe 2, 0x41400000+ram_delta, 1
    probe 2, 0x41a01000+ram_delta, 1
    probe 2, 0x41a02000+ram_delta, 1
    .if {has_cable}
    probe 2, 0x11007000, 1
    probe 2, 0x11000000, 1
    .endif
    .if {has_usb}
    no_usb
    no_shelves
    .endif
    add r7, r7, #{task_bytes}
    ldrd r2, r3, [r7, #72]
    mcrr p15, 0, r2, r3, c2
    isb
    check_relocation 0, 0, 1
    probe 2, 0x41000000+ram_delta, 1
    user_page 3, 0x41a00000+ram_delta, 0xff, 0x980
    user_page 3, 0x41a01000+ram_delta, 0x44, 0x900
    .if {pmic_dma}
    user_page 3, 0x41a02000+ram_delta, 0x44, 0x900
    .else
    probe 2, 0x41a02000+ram_delta, 1
    .endif
    probe 2, 0x41a03000+ram_delta, 1
    user_page 3, 0x41bff000+ram_delta, 0xff, 0x980
    .if {has_cable}
    probe 3, 0x11007000, 0
    probe 2, 0x11006000, 1
    probe 2, 0x11008000, 1
    probe 3, 0x11000000, 0
    .endif
    .if {has_usb}
    no_usb
    no_shelves
    b 1f
    .ltorg
1:
    // Task 4 in the USB profile is a one-shot worker, never a card task.
    add r7, r7, #{task_bytes}
    ldrd r2, r3, [r7, #72]
    mcrr p15, 0, r2, r3, c2
    isb
    .irp addr, 0x11211000, 0x11212000, 0x11213000
    probe 3, \addr, 0
    .endr
    .irp addr, 0x11210000, 0x11214000, 0x11230000, 0x1400d000, 0x1001e000, 0x40800000+ram_delta, 0x41000000+ram_delta, 0x41bff000+ram_delta, 0x41e00000, 0x41fff000, 0x42010000, 0x47fff000, 0x49000000
    probe 2, \addr, 1
    .endr
    user_page 3, 0x41c00000+ram_delta, 0xff, 0x980
    user_page 3, 0x41dff000+ram_delta, 0xff, 0x980
    .irp addr, 0x42000000, 0x42001000, 0x42002000, 0x42003000, 0x42004000, 0x42005000, 0x42006000, 0x42007000, 0x42008000, 0x42009000, 0x4200a000, 0x4200b000, 0x4200c000, 0x4200d000, 0x4200e000, 0x4200f000
    user_page 3, \addr, 0x44, 0x900
    .endr
    .irp addr, 0x48000000, 0x48200000, 0x48400000, 0x48600000, 0x48800000, 0x48a00000, 0x48c00000, 0x48e00000, 0x48fff000
    probe 2, \addr, 0
    probe 3, \addr, 1
    .endr
    append_bank 0
    connector
    .endif
    .if {has_card}
    add r7, r7, #{task_bytes}
    ldrd r2, r3, [r7, #72]
    mcrr p15, 0, r2, r3, c2
    isb
    probe 2, 0x41000000+ram_delta, 1
    probe 2, 0x41a01000+ram_delta, 1
    probe 2, 0x41a02000+ram_delta, 1
    .endif
    adr r1, runtime_vectors
    mcr p15, 0, r1, c12, c0, 0
    isb
    b resume

.balign 32
runtime_vectors:
    b fault
    b undefined
    b syscall
    b instruction_abort
    b data_abort
    b fault
    b interrupt
    b fault

// No nested exceptions. Each exception mode has its own banked SP and LR.
// Use one aligned kernel stack, saving the user bank with STM^ before Rust.
.macro trap name, reason, adjustment
\name:
    cpsid aif
    // Banked SP is scratch here. Reject nested kernel exceptions before
    // writing a user frame over the active handler's stack.
    mrs sp, spsr
    and sp, sp, #31
    cmp sp, #16
    .if \reason >= 2
    movne r0, #\reason
    bne kernel_exception
    .else
    bne fault
    .endif
    ldr sp, =kernel_sp
    sub sp, sp, #72
    stmia sp, {{r0-r14}}^
    nop
    mrs r2, spsr
    str r2, [sp, #64]
    sub r3, lr, #\adjustment
    str r3, [sp, #60]
    mov r0, sp
    mov r1, #\reason
    bl dispatch
    b resume
.endm
trap syscall, 0, 0
trap interrupt, 1, 4
trap undefined, 2, 4
trap instruction_abort, 3, 4
trap data_abort, 4, 8

resume:
    ldrd r2, r3, [r0, #72]
    dsb ish
    mcrr p15, 0, r2, r3, c2
    isb
    clrex
    ldr lr, [r0, #60]
    ldr r3, [r0, #64]
    msr spsr_cxsf, r3
    ldmia r0, {{r0-r14}}^
    nop
    movs pc, lr
.global fault
fault:
    mov r0, #8
kernel_exception:
    orr r0, r0, #0xff00
.global terminal_fault
terminal_fault:
    // No stack, no UART, no storage. Publish the magic last. A partial
    // record is an error, never a successful shutdown or a valid report.
    cpsid aif
    ldr r1, =__zero_fault_record
    ldr r2, =0x5a464c31
    str r0, [r1, #4]
    mvn r3, r0
    str r3, [r1, #8]
    mvn r3, r2
    str r3, [r1, #12]
    dsb sy
    str r2, [r1]
    dsb sy
shutdown:
    ldr r0, =0x84000008
    smc #0
    b park
    .ltorg
