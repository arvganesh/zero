//! The startup loader and the reader's one-shot USB task use separate banks.
//! Pending candidate data is never exposed through the active book object.
use super::{book, irq32, usb_ecm};
use inklab::{shelf_check, usb_books::Import};

#[inline]
fn attached(attachment: u32) -> bool {
    #[cfg(feature = "bellatrix-cable")]
    {
        // This task has no access to the PMIC. The reader sampled external
        // power before handing off. Reject any change to that attachment.
        inklab::connector::standard_port(attachment) && super::cable::read() == attachment
    }
    #[cfg(not(feature = "bellatrix-cable"))]
    {
        let _ = attachment;
        true
    }
}

fn transfer(
    attachment: u32,
    slot: &mut [u8],
    attempt: u8,
    started: u64,
    current: Option<&[u8]>,
) -> Option<()> {
    let mut rx = if current.is_some() {
        Import::for_append(slot, attempt)?
    } else {
        Import::for_attempt(slot, attempt)?
    };
    let mut frame = [0; 1514];
    if !attached(attachment)
        || !usb_ecm::connect()
        || !attached(attachment)
        || !usb_ecm::send(&rx.reply())
    {
        return None;
    }
    // Each exchange is bounded by the controller driver. Also put a hard
    // bound on the aggregate time even if a peer keeps sending slowly.
    loop {
        let n = usb_ecm::receive(&mut frame)?;
        if !attached(attachment)
            || inklab::counter().wrapping_sub(started) > 60 * u64::from(irq32::SECOND)
        {
            return None;
        }
        let done = rx.accept_checked(frame.get(..n)?, |payload| match current {
            Some(original) => shelf_check::extends(original, payload),
            None => shelf_check::valid(payload),
        })?;
        if !attached(attachment) || !usb_ecm::send(&rx.reply()) {
            return None;
        }
        if done {
            return Some(());
        }
    }
}

#[cfg(not(feature = "bellatrix-cable"))]
pub(super) fn load() -> bool {
    // SAFETY: the entry check accepted both fixed intervals. CPU0 owns
    // this slot exclusively until the read-only EL0 mapping is installed.
    // The USB descriptors point only at separate short DMA buffers.
    let slot = unsafe { core::slice::from_raw_parts_mut(book::BASE as *mut u8, book::CAPACITY) };
    receive(slot, None, 0)
}

pub(super) fn append(attachment: u32) -> bool {
    // SAFETY: the scheduler has blocked the caller and granted this task
    // read-only access to the immutable baseline. Only this one-shot task can
    // write the separate staging bank. No reader reference exists to it yet.
    let base = unsafe { core::slice::from_raw_parts(book::BASE as *const u8, book::CAPACITY) };
    let slot =
        unsafe { core::slice::from_raw_parts_mut(book::APPEND_BASE as *mut u8, book::CAPACITY) };
    let length = u32::from_le_bytes([base[12], base[13], base[14], base[15]]) as usize;
    let Some(payload) = base[4096..].get(..length) else {
        return false;
    };
    // Startup already validated the immutable baseline. Check its envelope
    // again before accepting a candidate which claims to extend it.
    if &base[..8] != b"ZERORAM1" || inklab::journal::crc32(payload).to_le_bytes() != base[16..20] {
        return false;
    }
    receive(slot, Some(payload), attachment)
}

fn receive(slot: &mut [u8], current: Option<&[u8]>, attachment: u32) -> bool {
    if !attached(attachment) {
        return false;
    }
    let started = inklab::counter();
    // A fresh attachment always requires a new explicit user request.
    let attempts = if cfg!(feature = "bellatrix-cable") {
        1
    } else {
        3
    };
    for attempt in 0..attempts {
        let complete = transfer(attachment, slot, attempt, started, current).is_some();
        let stopped = usb_ecm::stop();
        if complete && stopped && attached(attachment) {
            return true;
        }
        // A shorter retry must never inherit a byte of a failed shelf.
        // Clear even after losing the final acknowledgement.
        slot.fill(0);
        irq32::barrier();
        if !stopped || inklab::counter().wrapping_sub(started) >= 60 * u64::from(irq32::SECOND) {
            break;
        }
    }
    false
}
