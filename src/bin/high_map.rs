//! Before entering the relocated reader, compare the live translation
//! tables to the fixed simulator contract. Never follow a descriptor as a
//! pointer. A stale low page can hide behind a valid high virtual address.
use super::{BLOCK, DEVICE_PAGE, DMA_RAM, HASH, INPUT, Maps, PANEL, READER, RO, USER_RW, XN};

type Table = [u64; 512];

fn link(table: &Table) -> u64 {
    table.as_ptr() as u64 | 3
}

fn matches(table: &Table, expected: impl Fn(usize) -> u64) -> bool {
    table.iter().enumerate().all(|(i, entry)| {
        // SAFETY: aligned, initialized descriptors, on the sole boot CPU
        // with IRQs masked. Check what the walker will actually consume.
        unsafe { core::ptr::read_volatile(entry) == expected(i) }
    })
}

pub(super) fn valid(m: &Maps, id: usize, ttbr: u64) -> bool {
    if ttbr != (m.root.as_ptr() as u64 | ((id as u64 + 1) << 48)) {
        return false;
    }
    let root = |i: usize| match i {
        0 => link(&m.device_l2),
        1 => link(&m.ram),
        _ => 0,
    };
    let devices = |i: usize| match i << 21 {
        0x0c00_0000 => 0x0c00_0000 | (DEVICE_PAGE & !2),
        #[cfg(feature = "sim-toprgu")]
        0x1000_0000 if id == READER => link(&m.input_l3),
        0x1000_0000 if id == INPUT => link(&m.input_l3),
        0x1100_0000 => link(&m.serial_l3),
        0x1400_0000 => link(&m.device_l3),
        #[cfg(feature = "bellatrix-mdp")]
        0x1500_0000 if id == PANEL => link(&m.mdp_l3),
        _ => 0,
    };
    let mmio = DEVICE_PAGE | USER_RW;
    // The panel alone gets the three MDP register pages. Neither the
    // old nor the relocated WROT output buffer gets a CPU mapping.
    #[cfg(feature = "bellatrix-mdp")]
    if !matches(&m.mdp_l3, |i| match i {
        1 | 7 | 10 if id == PANEL => (0x1500_0000 + (i << 12)) as u64 | mmio,
        _ => 0,
    }) {
        return false;
    }
    let panel = |i: usize| match i {
        4 | 6..=10 | 13 if id == PANEL => (0x1400_0000 + (i << 12)) as u64 | mmio,
        _ => 0,
    };
    let serial = |i: usize| match i {
        #[cfg(feature = "sim-journal")]
        255 if id == READER => 0x110f_f000 | mmio,
        0 if id == INPUT => 0x1100_0000 | mmio,
        2 => 0x1100_2000 | if id == INPUT { mmio } else { DEVICE_PAGE },
        _ => 0,
    };
    let input = |i: usize| match i {
        #[cfg(feature = "sim-toprgu")]
        7 if id == READER => 0x1000_7000 | DEVICE_PAGE,
        #[cfg(feature = "sim-live-power")]
        25 if id == INPUT => 0x1001_9000 | mmio,
        #[cfg(feature = "sim-lid")]
        5 if id == INPUT => 0x1000_5000 | mmio | RO,
        11 | 30 if id == INPUT => (0x1000_0000 + (i << 12)) as u64 | mmio,
        _ => 0,
    };
    let rw = BLOCK | XN | USER_RW;
    let ram = |i: usize| {
        let base = 0x4000_0000 + (i << 21);
        let attrs = match (base, id) {
            (0x4600_0000, _) => BLOCK | USER_RW | RO,
            (0x4620_0000, _) => BLOCK | XN,
            (0x4640_0000, READER) | (0x4660_0000, HASH) | (0x4780_0000, PANEL) => rw,
            (0x4680_0000..=0x46e0_0000, READER) => rw,
            (0x4680_0000..=0x46c0_0000, HASH | PANEL) => rw | RO,
            (0x46e0_0000, HASH | PANEL) | (0x47a0_0000, INPUT) => return link(&m.buffer_l3),
            (0x4700_0000 | 0x4720_0000, PANEL) => DMA_RAM,
            (0x4800_0000..=0x48e0_0000, READER) => rw | RO,
            (0x4980_0000, READER) => return link(&m.buffer_l3),
            _ => return 0,
        };
        base as u64 | attrs
    };
    let buffer = |i: usize| match id {
        READER if i < 8 => (0x4980_0000 + (i << 12)) as u64 | DMA_RAM | 3,
        HASH | PANEL => {
            let addr = 0x46e0_0000 + (i << 12);
            if addr < 0x4680_0000 + inklab::BYTES {
                addr as u64 | rw | RO | 3
            } else {
                0
            }
        }
        INPUT => match i {
            1 => 0x47a0_1000 | DMA_RAM | 3,
            2 if cfg!(feature = "sim-live-power") => 0x47a0_2000 | DMA_RAM | 3,
            2 | 3 => 0,
            _ => (0x47a0_0000 + (i << 12)) as u64 | rw | 3,
        },
        _ => 0,
    };
    matches(&m.root, root)
        && matches(&m.ram, ram)
        && matches(&m.device_l2, devices)
        && matches(&m.device_l3, panel)
        && matches(&m.serial_l3, serial)
        && matches(&m.input_l3, input)
        && matches(&m.buffer_l3, buffer)
}
