//! ARM32 AO5 emulator. Single-contact FocalTech, MediaTek I2C2 and EINT15.
use super::irq32::{IO_TIMEOUT, SECOND, TIMEOUT, barrier, eoi, wait_for};
#[cfg(feature = "amaro-reader")]
use core::arch::asm;
use core::ptr::{read_volatile, write_volatile};

pub const EINT: usize = 0x1000_b000;
pub const I2C: usize = 0x1001_e000;
pub const DMA: usize = 0x1100_0180;
const UART: usize = super::UART as usize;
const PIN: u32 = 1 << 15;
const UART_IRQ: u32 = 32 + 24;
const EINT_IRQ: u32 = 32 + 86;
const I2C_IRQ: u32 = 32 + 117;
pub(super) const IDLE_TICKS: u32 = 120 * SECOND;
pub(super) const IDLE: u32 = 1 << 30;
use inklab::touch_report::{LEN as REPORT_LEN, decode};

// Keep variable-length native waits separate from input and PMIC commands.
// A zero timeout would be an indefinite wait in the IRQ broker.
const IDLE_WAIT: u32 = 1 << 31;
pub(super) fn idle_wait(ticks: u32) -> u32 {
    IDLE_WAIT | ticks.clamp(1, IDLE_TICKS)
}

fn write(addr: usize, value: u32) {
    // SAFETY: fixed aligned MMIO addresses, only mapped by the input driver.
    unsafe { write_volatile(addr as *mut u32, value) }
}

fn read(addr: usize) -> u32 {
    // SAFETY: same register mappings as write().
    unsafe { read_volatile(addr as *const u32) }
}

fn bus(offset: usize, value: u16) {
    // SAFETY: MT8512 v1 controller registers use halfword accesses.
    unsafe { write_volatile((I2C + offset) as *mut u16, value) }
}

fn status() -> u16 {
    // SAFETY: fixed halfword-aligned I2C2 interrupt status register.
    unsafe { read_volatile((I2C + 0x0c) as *const u16) }
}

// Non-cacheable, identity-mapped simulator DMA. Keep both buffers outside the
// first page which the scheduler zeroes on service restart. Neither the
// scheduler nor a UART-only service may reuse an uncertain DMA buffer.
const TX: *mut u8 = (inklab::RAM_BASE + 0x1a0_1000) as *mut u8;
const RX: *mut [u8; REPORT_LEN] = (inklab::RAM_BASE + 0x1a0_1040) as *mut _;
const POISON: u8 = 0xa5;
const CHIP_ID: u32 = 0x5452;
// Contact kind 3 cancels an in-progress gesture. Bit 29 distinguishes an
// offline transport from a well-transferred but unsupported gesture.
pub(super) const OFFLINE: u32 = inklab::touch_report::CANCEL | (1 << 29);

fn transfer(reg: u8) -> Option<[u8; REPORT_LEN]> {
    let len = match reg {
        0xa3 | 0x9f => 1,
        1 => REPORT_LEN as u32,
        _ => return None,
    };
    if read(DMA + 8) != 0 || status() != 0 {
        return None;
    }
    barrier();
    // SAFETY: the driver owns these buffers and serializes transfers.
    unsafe {
        write_volatile(TX, reg);
        write_volatile(RX, [POISON; REPORT_LEN]);
    }
    bus(0x10, 0x33e); // combined write/read, repeated START, DMA and ACK checks
    bus(0x04, 0x38 << 1);
    bus(0x38, 1);
    bus(0x08, 15);
    bus(0x14, 1);
    bus(0x6c, len as u16);
    bus(0x18, 2);
    write(DMA, 0);
    write(DMA + 0x18, 0);
    write(DMA + 0x54, 0);
    write(DMA + 0x58, 0);
    write(DMA + 0x1c, TX as u32);
    write(DMA + 0x20, RX as u32);
    write(DMA + 0x24, 1);
    write(DMA + 0x28, len);
    barrier();
    write(DMA + 8, 1);
    // APDMA and the I2C controller are separate register windows.
    barrier();
    bus(0x24, 1);
    let id = wait_for(IO_TIMEOUT, I2C_IRQ);
    let result = status();
    // amaro32 clears DMA_EN on completion, Bellatrix leaves it enabled.
    // Mask and acknowledge the source before releasing any delivered IRQ.
    bus(0x08, 0);
    bus(0x0c, result);
    write(DMA + 8, 0);
    barrier();
    eoi(id);
    if id != I2C_IRQ || result != 1 || status() != 0 || read(DMA + 8) != 0 {
        return None;
    }
    barrier();
    // SAFETY: only a successful completion permits consuming RX. Both
    // simulators fill byte 20 on report reads (default 0xff, v2 0x00).
    let bytes = unsafe { read_volatile(RX) };
    (bytes[len as usize - 1] != POISON).then_some(bytes)
}

fn probe() -> Option<()> {
    let hi = transfer(0xa3)?[0];
    let lo = transfer(0x9f)?[0];
    (u32::from(u16::from_be_bytes([hi, lo])) == CHIP_ID).then_some(())
}

#[cfg(feature = "sim-lid")]
pub(super) const GPIO: usize = 0x1000_5000;
#[cfg(feature = "sim-lid")]
const HALL: u32 = 1 << 14;

struct Input {
    #[cfg(feature = "sim-lid")]
    lid: inklab::lid::Lid,
    #[cfg(feature = "bellatrix-cable")]
    detector_failed: bool,
    initialized: bool,
    online: bool,
}

// Only the scheduler self-test deliberately resets this driver before
// identification and again between pages. Preserve an idle marker outside
// the reset page, invalidated *before* every transaction or contact read.
#[cfg(feature = "kernel-check")]
const IDLE_MARKER: *mut u32 = (inklab::RAM_BASE + 0x1a0_1080) as *mut u32;
#[cfg(feature = "kernel-check")]
const CLEAN: u32 = 0x544f_5543;

fn mark_idle(_idle: bool) {
    #[cfg(feature = "kernel-check")]
    // SAFETY: dedicated private cache line, outside all DMA destinations.
    unsafe {
        write_volatile(IDLE_MARKER, if _idle { CLEAN } else { 0 });
    }
}

fn may_probe(generation: u32, op: u32) -> bool {
    if generation == 0 {
        return op == 5;
    }
    #[cfg(feature = "kernel-check")]
    {
        // Generation 1 is the test's intentional fault before any DMA.
        // SAFETY: generation 2 follows the initialized driver's idle marker.
        generation == 1 && op == 5
            || generation == 2 && unsafe { read_volatile(IDLE_MARKER) == CLEAN }
    }
    #[cfg(not(feature = "kernel-check"))]
    false
}

// UART and touch use independent interrupts. A cover-open can arrive
// before a queued touch even when the touch happened first. At the end
// of the wake scan discard only reports already pending on EINT15. The
// input task keeps that pin masked here and never dequeues a UART byte.
#[cfg(feature = "reading-room")]
pub(super) const WAKE_BOUNDARY: u32 = 20;

#[cfg(feature = "reading-room")]
fn finish_wake(state: &mut Input) -> u32 {
    if !state.online {
        return 0;
    }
    let start = inklab::counter();
    let mut remaining = 32; // Full virtual FocalTech FIFO.
    while read(EINT) & PIN != 0 {
        mark_idle(false);
        if remaining == 0 || inklab::counter().wrapping_sub(start) >= u64::from(SECOND / 4) {
            state.online = false;
            return OFFLINE;
        }
        write(EINT + 0x40, PIN);
        if transfer(1).is_none() {
            state.online = false;
            return OFFLINE;
        }
        remaining -= 1;
        mark_idle(true);
    }
    0
}

// Bellatrix latches active levels on unmask. Arm the opposite level so
// a change between sampling and unmasking interrupts the next wait. Never
// clear EINT15 while handling a cover sample (or vice versa).
#[cfg(feature = "sim-lid")]
fn lid_wait(state: &mut Input, ticks: u32) -> Result<u32, u32> {
    use inklab::lid::Action;
    let high = read(GPIO) & HALL != 0;
    write(EINT + if high { 0x380 } else { 0x340 }, HALL);
    write(EINT + 0x40, HALL);
    match state.lid.sample(high, inklab::counter(), ticks) {
        Action::CancelContact => Err(inklab::touch_report::CANCEL),
        Action::Open => Err(b'}' as u32),
        Action::Close => Err(b'{' as u32),
        Action::Wait(deadline) => Ok(deadline),
    }
}

pub(super) fn input_service(op: u32, generation: u32) -> u32 {
    // SAFETY: the first private page is zeroed on boot and restart.
    // This location is disjoint from both input and telemetry DMA.
    let state = unsafe { &mut *((inklab::RAM_BASE + 0x1a0_0080) as *mut Input) };
    #[cfg(feature = "bellatrix-cable")]
    if op == super::detector::SAMPLE {
        if generation != 0 || !state.initialized {
            return u32::MAX;
        }
        return super::detector::service(&mut state.detector_failed);
    }
    #[cfg(feature = "bellatrix-power")]
    if matches!(op, super::pmic::STATUS | super::pmic::VOLTAGE) {
        // A service restart may have interrupted DMA even if status is
        // now clear. Never rearm or inspect its buffers after a restart.
        if generation != 0 || !state.initialized {
            return u32::MAX;
        }
        return super::pmic::service(op).unwrap_or(u32::MAX);
    }
    if !state.initialized {
        state.initialized = true;
        #[cfg(feature = "bellatrix-power")]
        if generation == 0 {
            super::pmic::initialize();
        }
        write(UART + 4, 0);
        write(EINT + 0xc0, PIN);
        #[cfg(feature = "sim-lid")]
        {
            write(EINT + 0xc0, HALL);
            write(EINT + 0x400, read(EINT + 0x400) | HALL);
            write(EINT + 0x180, HALL);
        }
        bus(0x08, 0);
        if may_probe(generation, op) {
            mark_idle(false);
            write(EINT + 0x400, read(EINT + 0x400) | PIN);
            write(EINT + 0x1c0, PIN); // edge
            write(EINT + 0x380, PIN); // falling
            state.online = probe().is_some();
            mark_idle(state.online);
        }
        if op != 5 && !state.online {
            return OFFLINE;
        }
    }
    if op == 5 {
        // A query never retries an uncertain or failed transaction.
        return if state.online { CHIP_ID } else { 0 };
    }

    #[cfg(feature = "reading-room")]
    if op == WAKE_BOUNDARY {
        return finish_wake(state);
    }
    let ticks = match op {
        3 => 0,           // indefinite, including standby
        7 => SECOND / 50, // KOReader mailbox
        _ if op & IDLE_WAIT != 0 => op & !IDLE_WAIT,
        _ => return 0,
    };
    #[cfg(feature = "sim-lid")]
    let ticks = match lid_wait(state, ticks) {
        Ok(ticks) => ticks,
        Err(event) => return event,
    };
    let pins = if state.online { PIN } else { 0 };
    #[cfg(feature = "sim-lid")]
    let pins = pins | HALL;
    write(UART + 4, 1);
    let id = if pins != 0 {
        write(EINT + 0x100, pins);
        let id = wait_for(ticks, 0);
        write(EINT + 0xc0, pins);
        id
    } else {
        wait_for(ticks, UART_IRQ)
    };
    write(UART + 4, 0);
    if id == TIMEOUT {
        #[cfg(feature = "sim-lid")]
        if state.lid.covered() {
            // The cover deadline may be earlier than the idle deadline.
            // Return to the reader to recompute both against the counter.
            return 0;
        }
        return if op & IDLE_WAIT != 0 { IDLE } else { 0 };
    }
    if id == UART_IRQ {
        let ch = read(UART);
        eoi(id);
        #[cfg(feature = "sim-lid")]
        {
            // Block navigation immediately, even during close debounce.
            // Simulated supply reports may still refresh the status.
            let key = ch as u8;
            let supply = matches!(key, b'[' | b']' | b'=' | b'!' | b'~');
            if matches!(key, b'{' | b'}') || (state.lid.covered() && !supply) {
                return 0;
            }
        }
        return ch & 255;
    }
    #[cfg(feature = "sim-lid")]
    if id == EINT_IRQ && read(EINT) & HALL != 0 {
        let event = lid_wait(state, ticks).err().unwrap_or(0);
        eoi(id);
        return event;
    }
    mark_idle(false);
    let valid = state.online && id == EINT_IRQ && read(EINT) & PIN != 0;
    if valid {
        write(EINT + 0x40, PIN);
    }
    eoi(id);
    if valid && let Some(report) = transfer(1) {
        mark_idle(true);
        #[cfg(feature = "sim-lid")]
        if state.lid.covered() {
            return 0;
        }
        return decode(&report);
    }
    state.online = false;
    OFFLINE
}

#[cfg(feature = "amaro-reader")]
pub fn identify() -> u32 {
    let id: u32;
    // SAFETY: SVC 5 returns the chip ID, preserving r3-r14.
    unsafe { asm!("svc #5", out("r0") id, out("r1") _, out("r2") _, options(nostack)) }
    if id == CHIP_ID { id } else { 0 }
}

// Gesture policy stays in the user task. A press alone never turns a page.
#[cfg(all(feature = "amaro-reader", not(feature = "reading-room")))]
pub fn navigation(start: &mut Option<(u32, u32)>, event: u32) -> u8 {
    if event & inklab::touch_report::CONTACT == 0 {
        return event as u8;
    }
    let (x, y) = (event & 4095, (event >> 12) & 4095);
    match (event >> 24) & 3 {
        0 => *start = Some((x, y)),
        1 => {
            if let Some((sx, sy)) = start.take() {
                let dx = x.abs_diff(sx);
                let dy = y.abs_diff(sy);
                if dx >= 128 && dx > dy {
                    return if x < sx { b'n' } else { b'p' };
                }
                if dx <= 48 && dy <= 48 {
                    return if x < inklab::WIDTH as u32 / 2 {
                        b'p'
                    } else {
                        b'n'
                    };
                }
            }
        }
        2 => (),
        _ => *start = None,
    }
    0
}
