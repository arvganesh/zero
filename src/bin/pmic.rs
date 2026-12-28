//! Read-only BD71828 telemetry for the Bellatrix4 Amaro simulator.
//! The virtual I2C controller completes synchronously on START. No IRQ
//! subscription, charger programming or register-write operation is needed.
use super::irq32::barrier;
use core::{
    arch::asm,
    ptr::{read_volatile, write_volatile},
};

pub(super) const I2C: usize = 0x1001_9000;
const DMA: usize = 0x1100_0100;
const ADDRESS: u16 = 0x4b;
// I2C1 shares the input driver's existing DMA page with I2C2.
const _: () = assert!(DMA >> 12 == super::touch::DMA >> 12);
const _: () = assert!(I2C >> 21 == super::touch::I2C >> 21);

// Dedicated non-cacheable page, separate from touch DMA and the first
// private page cleared on driver reset. The marker is not a DMA target.
const PAGE: usize = inklab::RAM_BASE + 0x01a0_2000;
const TX: *mut u8 = PAGE as *mut u8;
const RX: *mut [u8; 2] = (PAGE + 0x40) as *mut _;
const OWNER: *mut u32 = (PAGE + 0x80) as *mut u32;
#[cfg(feature = "sim-live-power")]
const _: () = assert!(PAGE == 0x47a0_2000);

// Keep the audited DMA and ownership locations in the stripped image.
#[cfg(all(target_arch = "arm", feature = "sim-live-power"))]
core::arch::global_asm!(
    r#".pushsection .rodata.zero_power,"aR",%progbits
    .word {tx}, {tx_inv}, {rx}, {rx_inv}, {owner}, {owner_inv}
    .popsection"#,
    tx = const PAGE as u32,
    tx_inv = const !(PAGE as u32),
    rx = const (PAGE + 0x40) as u32,
    rx_inv = const !((PAGE + 0x40) as u32),
    owner = const (PAGE + 0x80) as u32,
    owner_inv = const !((PAGE + 0x80) as u32),
);
const READY: u32 = 0x504d_4943;
const POISON: u8 = 0xff;

#[repr(u8)]
#[derive(Clone, Copy)]
enum Register {
    Battery = 0x67,
    Input = 0x68,
    Charger = 0x65,
    TemperatureStatus = 0x6c,
    Voltage = 0x8c,
    Temperature = 0xa1,
}

fn controller(offset: usize, value: u16) {
    // SAFETY: fixed, halfword-aligned I2C1 controller registers.
    unsafe { write_volatile((I2C + offset) as *mut u16, value) }
}

fn dma(offset: usize, value: u32) {
    // SAFETY: fixed, word-aligned I2C1 DMA controller registers.
    unsafe { write_volatile((DMA + offset) as *mut u32, value) }
}

fn bus_read(offset: usize) -> u16 {
    // SAFETY: fixed halfword-aligned I2C1 registers, not PMIC interrupt flags.
    unsafe { read_volatile((I2C + offset) as *const u16) }
}

fn enabled() -> u32 {
    // SAFETY: word-aligned DMA1 enable register.
    unsafe { read_volatile((DMA + 0x08) as *const u32) }
}

fn idle() -> bool {
    enabled() == 0 && bus_read(0x24) == 0 && bus_read(0x0c) == 0
}

fn mark(ready: bool) {
    // SAFETY: input is the sole owner of this aligned, non-DMA word.
    unsafe { write_volatile(OWNER, if ready { READY } else { 0 }) }
    barrier();
}

// Called exactly once by generation zero during input initialization.
pub(super) fn initialize() {
    mark(idle());
}

fn read(register: Register) -> Option<[u8; 2]> {
    // SAFETY: private word initialized before accepting telemetry. Consume
    // permission *before* checking the controller. Every early exit after
    // this point leaves the channel disarmed for the rest of this VM.
    if unsafe { read_volatile(OWNER) } != READY {
        return None;
    }
    mark(false);
    if !idle() {
        return None;
    }
    barrier();
    let length = if matches!(register, Register::Voltage | Register::Temperature) {
        2
    } else {
        1
    };
    // SAFETY: the input service serializes all requests. Only the register
    // pointer goes on the outgoing leg. No PMIC data byte follows it.
    unsafe {
        write_volatile(TX, register as u8);
        write_volatile(RX, [POISON; 2]);
    }
    controller(0x08, 0); // masked throughout
    controller(0x38, 1); // clear controller FIFO
    controller(0x10, 0x33e); // repeated START, direction change, DMA, ACK checks
    controller(0x04, ADDRESS << 1);
    controller(0x14, 1);
    controller(0x6c, length);
    controller(0x18, 2);
    dma(0x18, 0);
    dma(0x54, 0);
    dma(0x58, 0);
    dma(0x1c, TX as u32);
    dma(0x20, RX as u32);
    dma(0x24, 1);
    dma(0x28, u32::from(length));
    barrier();
    if !idle() {
        return None;
    }
    dma(0x08, 1);
    barrier();
    if enabled() != 1 {
        return None;
    }
    controller(0x24, 1);
    barrier();
    let mut status = 0;
    for _ in 0..256 {
        status = bus_read(0x0c);
        if status != 0 {
            break;
        }
    }
    // Bellatrix4 completes synchronously and retains both enable bits.
    // Never force an uncertain transfer idle or acknowledge a stale IRQ.
    if status != 1 || bus_read(0x24) != 1 || enabled() != 1 {
        return None;
    }
    controller(0x24, 0);
    dma(0x08, 0);
    controller(0x0c, 1);
    barrier();
    if !idle() {
        return None;
    }
    barrier();
    // SAFETY: successful transfer and barrier precede this private buffer read.
    let bytes = unsafe { read_volatile(RX) };
    // None of the six modeled replies contains 0xff. Reject partial DMA
    // and reject overrun of the unused byte in a one-byte reply.
    if bytes[0] == POISON || (bytes[1] == POISON) != (length == 1) {
        return None;
    }
    mark(true);
    Some(bytes)
}

// Each service reply fits in one register, leaving u32::MAX for a failed
// transfer or service restart. The caller supplies no bus or register address.
pub(super) const STATUS: u32 = 17;
pub(super) const VOLTAGE: u32 = 18;
pub(super) fn service(op: u32) -> Option<u32> {
    match op {
        STATUS => Some(u32::from_le_bytes([
            read(Register::Battery)?[0],
            read(Register::Input)?[0],
            read(Register::Charger)?[0],
            read(Register::TemperatureStatus)?[0],
        ])),
        VOLTAGE => {
            let voltage = u16::from_be_bytes(read(Register::Voltage)?);
            let temperature = u16::from_be_bytes(read(Register::Temperature)?);
            Some(u32::from(voltage) | (u32::from(temperature) << 16))
        }
        _ => None,
    }
}

pub(crate) struct Sample {
    pub bat_stat: u8,
    pub dcin_stat: u8,
    pub chg_state: u8,
    pub temp_stat: u8,
    pub vbat_raw: u16,
    pub temp_raw: u16,
}

pub(crate) fn sample() -> Option<Sample> {
    fn request(mut op: u32) -> Option<u32> {
        // SAFETY: SVC 17 forwards only the two telemetry operations to input.
        unsafe { asm!("svc #17", inout("r0") op, out("r1") _, out("r2") _, options(nostack)) }
        (op != u32::MAX).then_some(op)
    }
    let [bat_stat, dcin_stat, chg_state, temp_stat] = request(STATUS)?.to_le_bytes();
    let readings = request(VOLTAGE)?;
    Some(Sample {
        bat_stat,
        dcin_stat,
        chg_state,
        temp_stat,
        vbat_raw: readings as u16,
        temp_raw: (readings >> 16) as u16,
    })
}
