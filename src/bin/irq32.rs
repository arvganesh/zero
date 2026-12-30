//! ARM32 driver side of the kernel IRQ broker.
use core::arch::asm;

// AO5 uses a 13 MHz virtual counter. Timeout zero means no deadline.
pub(super) const SECOND: u32 = 13_000_000;
pub(super) const TIMEOUT: u32 = 27;
pub(super) const IO_TIMEOUT: u32 = 2 * SECOND;

pub(super) fn barrier() {
    // SAFETY: order device accesses and DMA before requesting completion.
    unsafe { asm!("dsb sy", options(nostack, preserves_flags)) }
}

/// Source zero accepts any device IRQ assigned to this service. A specific
/// source leaves other queued notifications untouched until the next wait.
pub(super) fn wait_for(mut ticks: u32, source: u32) -> u32 {
    barrier();
    // SAFETY: SVC 9 blocks the current driver until its interrupt or deadline.
    // The kernel owns both the virtual timer and the GIC CPU interface.
    unsafe { asm!("svc #9", inout("r0") ticks, in("r1") source, options(nostack)) }
    ticks
}

pub(super) fn wait_irq() -> u32 {
    wait_for(IO_TIMEOUT, 0)
}

pub(super) fn eoi(id: u32) {
    // Publish peripheral cleanup even when a timed-out DMA transfer
    // delivered no interrupt to release.
    barrier();
    if id != TIMEOUT {
        // SAFETY: SVC 10 releases the interrupt after deasserting the source.
        unsafe { asm!("svc #10", in("r0") id, options(nostack)) }
    }
}
