#![no_std]
//! Shared workload. Only the clock and the synchronous display handoff vary by guest.
/// Identity-mapped code and task memory move together in the high-RAM
/// simulator. The DTB, shelf and device addresses remain fixed.
pub const RAM_BASE: usize = if cfg!(feature = "high-ram") {
    0x4600_0000
} else {
    0x4000_0000
};

#[cfg(feature = "ao5-inspect")]
pub mod ao5_gpt;
pub mod bench;
pub mod cache;
#[cfg(feature = "bellatrix-cable")]
pub mod connector;
#[cfg(any(test, target_arch = "arm"))]
pub mod display_completion;
pub mod epd;
#[cfg(any(feature = "ram-shelf", feature = "ao5-inspect"))]
pub mod journal;
#[cfg(any(test, feature = "sim-lid"))]
pub mod lid;
pub mod packed;
#[cfg(any(test, target_arch = "arm"))]
pub mod panel_dma;
#[cfg(feature = "bellatrix-power")]
pub mod pmic_current;
#[cfg(feature = "bellatrix-power")]
pub mod pmic_status;
#[cfg(feature = "bellatrix-usb")]
pub mod shelf_check;
#[cfg(feature = "amaro")]
pub mod touch_report;
#[cfg(feature = "bellatrix-usb")]
pub mod usb_books;
#[cfg(target_arch = "wasm32")]
mod wasm;
pub use bench::{Device, benchmark, consume};
use font8x8::legacy::BASIC_LEGACY;

pub const WIDTH: usize = if cfg!(feature = "amaro") { 1272 } else { 1264 };
pub const HEIGHT: usize = if cfg!(feature = "amaro") { 1696 } else { 1680 };
pub const SIZE: usize = WIDTH * HEIGHT;
pub const SLOTS: usize = 3;
pub const BYTES: usize = SIZE * SLOTS;
pub type Page = [u8; SIZE];
pub type Frames = [u8; BYTES];
const _: () = assert!(cache::MAX * packed::LEN <= BYTES);

const LINES: &[&str] = &[
    "At six the ferry slid across the bay.",
    "Through the glass I watched a gull ride",
    "the bow wave all the way to the pier.",
    "",
    "The island was smaller than I remembered.",
    "Someone had painted the steps blue. At",
    "the top, an old man was selling pears",
    "in paper bags, two to a bag.",
    "",
    "I asked about the path to the lighthouse.",
    "He pointed to a narrow break in the wall.",
    "When the tide is out, he said, you can",
    "walk the whole way on the sand.",
    "",
    "By the time I reached the first bend,",
    "the ferry was a white thread on the sea.",
    "I sat down to eat one of the pears.",
    "It was still cold from the morning air.",
    "",
    "A little farther on, the track divided.",
    "There was a bicycle leaning on a gate,",
    "a bell on the handlebar and a map folded",
    "small enough to fit under the saddle.",
    "",
    "I could see the light above the trees.",
    "The door below it was already open.",
];

// Expand each possible 8-bit glyph row once at compile time. 6 KiB read-only.
const ROWS: [[u8; 24]; 256] = {
    let mut rows = [[255; 24]; 256];
    let mut bits = 0;
    while bits < 256 {
        let mut x = 0;
        while x < 24 {
            if bits & (1 << (x / 3)) != 0 {
                rows[bits][x] = 0;
            }
            x += 1;
        }
        bits += 1;
    }
    rows
};

fn text(dst: &mut Page, x: usize, y: usize, bytes: &[u8]) {
    for row in 0..8 {
        let start = (y + row * 3) * WIDTH + x;
        let end = start + bytes.len() * 24;
        for (chunk, &ch) in dst[start..end].chunks_exact_mut(24).zip(bytes) {
            chunk.copy_from_slice(&ROWS[BASIC_LEGACY[ch as usize][row] as usize]);
        }
        dst.copy_within(start..end, start + WIDTH);
        dst.copy_within(start..end, start + 2 * WIDTH);
    }
}

/// Synthetic plain-text pages, fixed line breaks, no filesystem or font shaping.
pub fn render(dst: &mut Page, page: u32) {
    dst.fill(255);
    text(dst, 96, 78, b"THE CROSSING");
    dst[141 * WIDTH + 96..141 * WIDTH + WIDTH - 96].fill(0);
    for i in 0..26 {
        let line = LINES[(i + page as usize * 7) % LINES.len()];
        text(dst, 96, 214 + i * 50, line.as_bytes());
    }
    let mut label = [b'0'; 4];
    let mut number = page;
    for d in label.iter_mut().rev() {
        *d += (number % 10) as u8;
        number /= 10;
    }
    text(dst, (WIDTH / 2 - 48) & !7, 1570, &label);
}

/// Simulated controller: read a sparse signature from the selected buffer.
/// No copy, DMA, panel refresh or optical measurement is included.
pub fn sample(frame: &Page) -> u64 {
    let mut hash = 0xcbf29ce484222325u64;
    for i in (0..SIZE).step_by(1009) {
        hash = (hash ^ u64::from(frame[i])).wrapping_mul(1099511628211);
    }
    hash
}

#[cfg(target_arch = "arm")]
pub fn counter() -> u64 {
    let (lo, hi): (u32, u32);
    // SAFETY: the AO5 kernel enables user CNTVCT reads via CNTKCTL.
    unsafe {
        core::arch::asm!("isb", "mrrc p15, 1, {}, {}, c14", "isb",
                         out(reg) lo, out(reg) hi, options(nostack));
    }
    (u64::from(hi) << 32) | u64::from(lo)
}

#[cfg(target_arch = "arm")]
pub fn frequency() -> u64 {
    let hz: u32;
    // SAFETY: read-only generic timer frequency.
    unsafe {
        core::arch::asm!("mrc p15, 0, {}, c14, c0, 0", out(reg) hz, options(nostack));
    }
    hz.into()
}

#[cfg(target_arch = "aarch64")]
pub fn counter() -> u64 {
    let t;
    // SAFETY: both guest kernels permit EL0 reads of the ARM virtual timer.
    unsafe { core::arch::asm!("isb", "mrs {}, cntvct_el0", "isb", out(reg) t, options(nostack)) }
    t
}
#[cfg(target_arch = "aarch64")]
pub fn frequency() -> u64 {
    let hz;
    // SAFETY: CNTFRQ_EL0 is a read-only frequency query for userspace.
    unsafe { core::arch::asm!("mrs {}, cntfrq_el0", out(reg) hz, options(nostack)) }
    hz
}

#[cfg(test)]
mod tests {
    extern crate std;
    use super::*;
    use std::{boxed::Box, vec};
    fn frames() -> Box<Frames> {
        let raw = vec![0u8; BYTES].into_boxed_slice();
        // SAFETY: both allocations have the same length in bytes and byte alignment.
        unsafe { Box::from_raw(Box::into_raw(raw) as *mut Frames) }
    }

    #[test]
    fn glyph_lookup_matches_scalar_pixels() {
        for (bits, row) in ROWS.iter().enumerate() {
            for (i, pixel) in row.iter().enumerate() {
                assert_eq!(*pixel, if bits & (1 << (i / 3)) == 0 { 255 } else { 0 });
            }
        }
    }

    #[test]
    fn mono_matches_every_pixel_for_all_line_offsets() {
        let mut store = frames();
        let mut golden = frames();
        for p in 1..=26 {
            let mono: &mut packed::Mono = (&mut store[..packed::LEN]).try_into().unwrap();
            let gray: &mut Page = (&mut golden[..SIZE]).try_into().unwrap();
            render(gray, p);
            packed::render(mono, p);
            assert!(
                gray.iter()
                    .enumerate()
                    .all(|(i, &v)| packed::pixel(mono, i) == v)
            );
            assert_eq!(packed::sample(mono), sample(gray));
        }
    }
    #[test]
    fn rejects_out_of_range_display_tickets() {
        let buf = frames();
        for id in [3, 127, 152, 253, 255] {
            assert_eq!(consume(id, &buf), None)
        }
        assert_eq!(consume(bench::PING, &buf), Some(bench::PONG));
    }
    #[test]
    fn navigation_matches_reference_with_reversals_and_jumps() {
        use cache::Policy::*;
        let mut store = frames();
        let mut golden = frames();
        for policy in [Demand, Ahead, Adaptive, Directional, Symmetric, Smart] {
            let config = bench::Config {
                mono: true,
                slots: 7,
                policy,
                synthetic_ns: 0,
            };
            let mut window = cache::Window::new(7, policy, 1024);
            for i in 0..256 {
                let page = bench::Trace::Mixed.page(i);
                let turn = window.turn(page);
                if !turn.hit {
                    config.fill(&mut store, turn.slot, page);
                }
                let reference: &mut packed::Mono = (&mut golden[..packed::LEN]).try_into().unwrap();
                packed::render(reference, page);
                let offset = packed::LEN * turn.slot;
                assert_eq!(&store[offset..offset + packed::LEN], &reference[..]);
                while let Some((slot, p)) = window.prefetch() {
                    config.fill(&mut store, slot, p);
                }
            }
        }
    }

    #[test]
    fn gray_five_slot_window_fill_is_bounded() {
        // Pairwise finding inklab-pair-cache-packed: Window allows odd slots
        // 3..=21 but a gray Frames store holds only 3 frames (BYTES=3*SIZE).
        // Config::fill now bounds-checks and skips out-of-range slots.
        let mut store = frames();
        let config = bench::Config {
            mono: false,
            slots: 5,
            policy: cache::Policy::Demand,
            synthetic_ns: 0,
        };
        let mut window = cache::Window::new(5, cache::Policy::Demand, 32);
        for page in 1..=8 {
            let turn = window.turn(page);
            config.fill(&mut store, turn.slot, page);
        }
    }

    #[test]
    fn resident_inactive_and_out_of_range_are_empty() {
        let window = cache::Window::new(3, cache::Policy::Demand, 32);
        assert_eq!(window.resident(3), (0, false));
        assert_eq!(window.resident(cache::MAX), (0, false));
    }

    #[test]
    fn consume_rejects_slot_three_while_fill_panics() {
        let store = frames();
        assert_eq!(consume(3, &store), None);
    }
}
