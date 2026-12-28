//! MAX20342 status only, on the Bellatrix4 virtual I2C0 controller.
//! There is no command to supply a register, program the detector or
//! consume its read-to-clear interrupt latches.
use super::irq32::barrier;
use core::{
    arch::asm,
    ptr::{read_volatile, write_volatile},
};

pub(super) const I2C: usize = 0x1100_7000;
const DMA_ENABLE: usize = 0x1100_0088;
const _: () = assert!(DMA_ENABLE >> 12 == super::touch::DMA >> 12);
pub(super) const SAMPLE: u32 = 19;
const SDP: u32 = 0x5344_5001;
const OFFLINE: u32 = 0x5344_5000;

fn read16(offset: usize) -> u16 {
    // SAFETY: fixed halfword-aligned registers mapped in the input task.
    unsafe { read_volatile((I2C + offset) as *const u16) }
}

fn write16(offset: usize, value: u16) {
    // SAFETY: fixed controller registers, never a caller-supplied address.
    unsafe { write_volatile((I2C + offset) as *mut u16, value) }
}

fn dma_idle() -> bool {
    // SAFETY: read-only observation within the input driver's DMA page.
    unsafe { read_volatile(DMA_ENABLE as *const u32) == 0 }
}

fn idle() -> bool {
    dma_idle() && read16(0x24) == 0 && read16(0x0c) == 0
}

fn receive<const N: usize>(register: u8) -> Option<[u8; N]> {
    if !matches!((register, N), (0, 1) | (7, 5)) || !idle() {
        return None;
    }
    // Combined transfer, exactly one outgoing pointer byte. The model's
    // data port requires byte MMIO, the setup registers require halfwords.
    write16(0x08, 0);
    write16(0x38, 1);
    write16(0x10, 0x33a); // repeated START, direction change, FIFO (no DMA)
    write16(0x04, 0x35 << 1);
    write16(0x14, 1);
    write16(0x6c, N as u16);
    write16(0x18, 2);
    // SAFETY: one fixed I2C0 FIFO byte, exclusively owned by input.
    unsafe { write_volatile(I2C as *mut u8, register) };
    barrier();
    if !idle() {
        return None;
    }
    write16(0x24, 1);
    barrier();
    for _ in 0..256 {
        let status = read16(0x0c);
        if status == 0 {
            continue;
        }
        // Like the virtual I2C1 model, START stays set on completion.
        if status != 1 || read16(0x24) != 1 || !dma_idle() {
            return None;
        }
        let mut data = [0; N];
        for byte in &mut data {
            // SAFETY: read at most five FIFO bytes after completion.
            *byte = unsafe { read_volatile(I2C as *const u8) };
        }
        write16(0x24, 0);
        write16(0x0c, 1);
        barrier();
        return idle().then_some(data);
    }
    None
}

pub(super) fn service(failed: &mut bool) -> u32 {
    if *failed {
        return u32::MAX;
    }
    // A bad bus reply disables detector use until a fresh guest boot.
    *failed = true;
    if receive::<1>(0) != Some([1]) {
        return u32::MAX;
    }
    let port = match receive::<5>(7) {
        Some([0x01, 0, 0x15, 0x20, 0x82]) => SDP,
        Some([0x02, 0, 0, 0, 0x80]) => OFFLINE,
        _ => return u32::MAX,
    };
    *failed = false;
    port
}

pub(super) fn standard_port() -> Option<bool> {
    let mut result = SAMPLE;
    // SAFETY: fixed input-service request with the same ABI as PMIC reads.
    unsafe { asm!("svc #17", inout("r0") result, out("r1") _, out("r2") _, options(nostack)) }
    match result {
        SDP => Some(true),
        OFFLINE => Some(false),
        _ => None,
    }
}
