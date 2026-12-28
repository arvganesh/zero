//! ARM32 AO5 QEMU display driver. The amaro32 model presents Y4.
//! The independent Bellatrix model consumes a full Y8 MDP output.
//! The emulator supplies clocks, power and waveform processing implicitly.
use super::irq32::{IO_TIMEOUT, SECOND, TIMEOUT, barrier, eoi, wait_for, wait_irq};
use core::arch::asm;
use core::ptr::{read_volatile, write_volatile};
use inklab::display_completion::{Fault, Pending, Status, WB_DONE};
pub use inklab::panel_dma::STAGING;
use inklab::panel_dma::{Model, Transfer};
use inklab::{BYTES, HEIGHT, SIZE, WIDTH, packed};

pub const BASE: usize = 0x1400_0000;
pub const MAX_POLLS: u32 = 2; // a single blocking wait should always suffice
#[cfg(feature = "bellatrix-mdp")]
pub const MDP: usize = 0x1500_0000;
const _: () = assert!(WIDTH == 1272 && HEIGHT == 1696 && SIZE == WIDTH * HEIGHT);
const MODEL: Model = if cfg!(feature = "amaro-iova") {
    Model::Translated
} else if cfg!(feature = "bellatrix-mdp") {
    Model::Bellatrix
} else {
    Model::Direct
};
const FINISH: u32 = 256;
const BUSY: u32 = 257;

// SVC only accepts a cache ticket. No user-supplied DMA pointers or MMIO.
pub fn request(mut op: u32) -> u32 {
    // SAFETY: the SVC handler restores r3-r14, with r0-r2 caller-clobbered.
    unsafe { asm!("svc #4", inout("r0") op, out("r1") _, out("r2") _, options(nostack)) }
    op
}

pub fn busy() -> bool {
    // The broker blocks through completion, so a nonzero reply is a fault.
    if request(BUSY) != 0 {
        super::display_failed()
    }
    false
}

pub fn wait_done() {
    if request(FINISH) != 0 {
        super::display_failed()
    }
}

fn write(offset: usize, value: u32) {
    // SAFETY: only display driver callers use constant offsets in mapped device pages.
    unsafe { write_volatile((BASE + offset) as *mut u32, value) }
}

fn read(offset: usize) -> u32 {
    // SAFETY: same register mapping as write().
    unsafe { read_volatile((BASE + offset) as *const u32) }
}

// MSB-first packed page to one luminance byte per pixel.
const EXPAND: [u64; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut bit = 0;
        while bit < 8 {
            if i & (128 >> bit) != 0 {
                table[i] |= 255u64 << (8 * bit);
            }
            bit += 1;
        }
        i += 1;
    }
    table
};

fn image(ticket: u32) -> Result<(), Fault> {
    let mono = ticket & 128 != 0;
    let stride = if mono { packed::LEN } else { SIZE };
    let slot = (ticket & 127) as usize;
    if slot >= BYTES / stride {
        return Err(Fault::BadTicket);
    }
    let addr = super::FRAMES as usize + slot * stride;
    // The controller only reads the panel's non-cacheable staging buffer.
    // Never give it a pointer into the reader's cached, reusable frames.
    // SAFETY: the slot lies within the frame pool and the reader is stopped
    // in IPC. The display owns staging until it starts the next transfer.
    // Display::handle rejects a second submission until scan completion.
    unsafe {
        if !mono {
            core::ptr::copy_nonoverlapping(addr as *const u8, STAGING as *mut u8, SIZE);
            return Ok(());
        }
        let src = core::slice::from_raw_parts(addr as *const u8, packed::LEN);
        let dst = core::slice::from_raw_parts_mut(STAGING as *mut u64, packed::LEN);
        for (pixel, byte) in dst.iter_mut().zip(src) {
            *pixel = EXPAND[*byte as usize];
        }
    }
    Ok(())
}

fn pair(lo: usize, hi: usize) -> u32 {
    (lo | hi << 16) as u32
}

#[cfg(feature = "bellatrix-mdp")]
fn wrot_status() -> u32 {
    // SAFETY: WROT status shares the panel task's mapped control page.
    unsafe { read_volatile((MDP + 0xa01c) as *const u32) }
}

// The Bellatrix simulator presents the WROT image directly. Transfer
// 1272 bytes per row, preserving all eight luminance bits of each pixel.
// Classic packed frames are expanded before reaching this function.
// The output is DMA-only and ends before the display service's stack.
#[cfg(feature = "bellatrix-mdp")]
fn copy_to_panel(transfer: Transfer) -> Result<(), Fault> {
    let output = transfer.output.ok_or(Fault::Geometry)?.register();
    let size = pair(WIDTH, HEIGHT);
    let stride = WIDTH as u32;
    let put = |offset: usize, value: u32| {
        // SAFETY: constant register offsets in the three display device pages.
        unsafe { write_volatile((MDP + offset) as *mut u32, value) }
    };
    // Recheck after staging, before publishing the output address.
    if wrot_status() != 0 {
        return Err(Fault::Stale);
    }
    write(0xdf08, output);
    put(0x7030, 7); // RDMA format Y8
    put(0x7038, 0); // no packed Y4 source
    put(0x7118, 0); // start at the selected frame slot
    put(0x7060, stride);
    put(0x7070, size);
    put(0x7f00, transfer.source.register());
    put(0x7000, 1);
    put(0xa000, 0); // WROT without rotation or reflection
    put(0xa020, 0); // no crop
    put(0xa02c, 0); // write from the first pixel of the output
    put(0xa024, size);
    put(0xa030, stride);
    put(0xa078, size);
    put(0xa088, 0); // Y8
    put(0xaf00, output);
    put(0xa07c, 1);
    barrier();
    put(0x1020, 1); // image mutex 0
    barrier();
    let done = wrot_status();
    put(0xa01c, 1);
    put(0x1020, 0);
    barrier();
    if done != 1 || wrot_status() != 0 {
        return Err(Fault::Writeback);
    }
    Ok(())
}

fn start(ticket: u32, partial: bool) -> Result<(), Fault> {
    let transfer = Transfer::for_model(MODEL).ok_or(Fault::Geometry)?;
    if status() != Status::default() {
        return Err(Fault::Stale);
    }
    #[cfg(feature = "bellatrix-mdp")]
    {
        // Reject stale MDP state before reusing staging or configuring HWTCON.
        if wrot_status() != 0 {
            return Err(Fault::Stale);
        }
        barrier();
    }
    image(ticket)?;
    barrier();
    // The sample reader's title and rule are invariant across pages.
    let y = if partial { 192 } else { 0 };
    let h = HEIGHT - y;
    write(0xd00c, pair(WIDTH, HEIGHT));
    if read(0xd00c) != pair(WIDTH, HEIGHT) {
        return Err(Fault::Geometry);
    }
    write(0x8010, 0x103); // image RDMA
    write(0x9010, 0x103); // working buffer RDMA
    write(0xa00c, 1);
    write(0xa00c, 0);
    write(0xa014, 0x50);
    write(0xa008, 1);
    write(0xa000, 3);
    #[cfg(feature = "bellatrix-mdp")]
    copy_to_panel(transfer)?;
    #[cfg(not(feature = "bellatrix-mdp"))]
    write(0xdf08, transfer.source.register());
    write(0xdf0c, u32::from(!partial));
    write(0xd060, 1 << 6);
    write(0xd064, WIDTH as u32);
    write(0xd020, pair(0, y));
    write(0xd024, pair(WIDTH, h));
    // Both passes must see dual mode, including on the very first frame.
    write(0x4d00, (HEIGHT * 2 + 1) as u32);
    for (plane, wb) in transfer.work.into_iter().enumerate() {
        write(0xdf04, wb.register());
        write(0xdf00, wb.register());
        let lut = (2 + plane as u32) << 4;
        barrier();
        write(0xd028, lut | 1);
        write(0xd028, lut);
        complete(Pending::Writeback)?;
    }
    write(0x4004, 2);
    write(0x400c, 1);
    let slot = if partial { 10 } else { 2 };
    for plane in 0..2 {
        let lut = 2 + plane as u32;
        write(0x4dc0, pair(y + HEIGHT * plane, 0));
        write(0x4dc4, pair(h, WIDTH));
        write(0x4dc8, (lut << 4) | (slot + plane as u32));
        write(0x4d04, read(0x4d04) | (1 << lut));
    }
    write(0x4204, 1);
    write(0x7004, 0x0c000000);
    write(0x7000, 0x800003ff);
    barrier();
    write(0x6000, 7);
    barrier();
    Ok(())
}

fn status() -> Status {
    Status {
        wb: read(0xa004),
        frame: read(0x4008),
        release: read(0x4d58),
        release_hi: read(0x4d5c),
        enabled: read(0x4d04) | read(0x4d08),
    }
}

fn acknowledge(observed: Status, keep: Status) {
    // WDMA and frame status clear on zero. LUT releases use a separate
    // write-one-to-clear register in each bank, followed by deassertion.
    if observed.wb != 0 {
        write(0xa004, 0);
    }
    if observed.frame != 0 && keep.frame == 0 {
        write(0x4008, 0);
    }
    if observed.release != 0 && keep.release == 0 {
        write(0x4d50, observed.release);
        write(0x4d50, 0);
    }
    if observed.release_hi != 0 {
        write(0x4d54, observed.release_hi);
        write(0x4d54, 0);
    }
    barrier();
}

fn complete(mut pending: Pending) -> Result<(), Fault> {
    // One wait for writeback. Scan has at most two waits since the first
    // valid IRQ proves *both* latches are set. A missed notification never
    // triggers the pipeline again.
    loop {
        let id = match pending {
            Pending::Idle => return Ok(()),
            Pending::Writeback => wait_for(IO_TIMEOUT, WB_DONE),
            Pending::Scan => wait_irq(),
            Pending::Frame | Pending::Release => wait_for(SECOND / 5, 0),
        };
        let observed = status();
        let next = pending.advance((id != TIMEOUT).then_some(id), observed);
        let keep = next.unwrap_or(Pending::Idle).expected();
        acknowledge(observed, keep);
        let after = status();
        // Even malformed or duplicate IRQs must be returned to the broker.
        // The deadline itself has no outstanding interrupt.
        eoi(id);
        pending = next?;
        if after != keep {
            return Err(Fault::ClearFailed);
        }
    }
}

struct Display {
    fault: u32,
    active: bool,
    drawn: bool,
}

impl Display {
    fn handle(&mut self, op: u32) -> Result<(), Fault> {
        match op {
            0..=255 if !self.active => {
                start(
                    op,
                    cfg!(all(feature = "amaro-reader", not(feature = "amaro-book"))) && self.drawn,
                )?;
                self.active = true;
            }
            // Submission remains asynchronous while the reader prefetches.
            // A successful busy() or complete() makes the next one idempotent.
            BUSY | FINISH => {
                if self.active {
                    complete(Pending::Scan)?;
                    self.drawn = true;
                    self.active = false;
                } else if status() != Status::default() {
                    return Err(Fault::Stale);
                }
            }
            _ => return Err(Fault::BadRequest),
        }
        Ok(())
    }
}

pub(super) fn hwtcon_service(op: u32, generation: u32) -> u32 {
    // A restarted task loses its private page and cannot establish whether
    // DMA was in flight. Only kernel-check intentionally restarts the idle
    // panel between pages. It must pass the same stale-status check.
    if generation != 0 && !cfg!(feature = "kernel-check") {
        return Fault::Restart as u32;
    }
    // SAFETY: the exclusive display task page starts all-zero. Never submit
    // another transfer or replace the original error after a failed call.
    let state = unsafe { &mut *((inklab::RAM_BASE + 0x180_0000) as *mut Display) };
    if state.fault == 0
        && let Err(fault) = state.handle(op)
    {
        state.fault = fault as u32;
    }
    state.fault
}
