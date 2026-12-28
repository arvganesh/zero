//! Bellatrix4's integrated MT8113 USB device model, exclusively for QEMU.
//! One CPU polls before the MMU and caches are enabled, with IRQs masked.
//! Only the simulator's scripted CDC ECM host and one bulk pair are supported.
use super::irq32::{SECOND, barrier};
use core::ptr::{copy_nonoverlapping, read_volatile, write_bytes, write_volatile};

const MAC: usize = 0x1121_1000;
const LV1IER: usize = 0x004;
const EPISR: usize = 0x080;
const EPIER: usize = 0x084;
const EP0CSR: usize = 0x100;
const RXCOUNT0: usize = 0x108;
const FIFO0: usize = 0x300;
const QISAR0: usize = 0x700;
const QISAR1: usize = 0x710;
const DEVICE_CONF: usize = 0x800;
const LINK_ISR: usize = 0x854;
const CAP_EPINFO: usize = 0xc10;
const POWER: usize = 0x2404;
const COMMON_ISR: usize = 0x241c;
const DEV_RST_CTRL: usize = 0x2e98; // IPPC + 0x98
const CONNECT: u32 = 1 << 6;
const SETUP: u32 = 1 << 17;
const TX_READY: u32 = 1 << 18;
const DATA_END: u32 = 1 << 19;
const HWO: u32 = 1;
const IOC: u32 = 1 << 7;
const MAX_FRAME: usize = 1514;
const DMA_END: usize = 0x4201_0000;

// One CDC control interface (notification IN 2), data interface 1 with
// alternate 0 idle and alternate 1 high-speed bulk IN 1 and OUT 1.
#[rustfmt::skip]
const CONFIG: [u8; 80] = [
    9, 2, 80, 0, 2, 1, 0, 0x80, 50,
    9, 4, 0, 0, 1, 2, 6, 0, 0,
    5, 0x24, 0, 0x10, 1,
    5, 0x24, 6, 0, 1,
    13, 0x24, 15, 1, 0, 0, 0, 0, 0xea, 5, 0, 0, 0,
    7, 5, 0x82, 3, 16, 0, 9,
    9, 4, 1, 0, 0, 10, 0, 0, 0,
    9, 4, 1, 1, 2, 10, 0, 0, 0,
    7, 5, 0x81, 2, 0, 2, 0,
    7, 5, 0x01, 2, 0, 2, 0,
];

fn read(offset: usize) -> u32 {
    // SAFETY: only aligned, fixed model registers are used.
    unsafe { read_volatile((MAC + offset) as *const u32) }
}

fn write(offset: usize, value: u32) {
    // SAFETY: the simulated MAC and IPPC registers are exclusively owned.
    unsafe { write_volatile((MAC + offset) as *mut u32, value) }
}

fn wait(ready: impl Fn() -> bool) -> bool {
    let start = inklab::counter();
    let mut next = 0;
    // Throttle MMIO reads to one per 50 us. The poll ceiling also applies
    // when the virtual counter is stopped.
    for _ in 0..8_000_000 {
        let elapsed = inklab::counter().wrapping_sub(start);
        if elapsed >= 2 * u64::from(SECOND) {
            break;
        }
        if elapsed >= next {
            if ready() {
                return true;
            }
            next = elapsed + u64::from(SECOND) / 20_000;
        }
    }
    false
}

fn setup(expected: [u8; 8]) -> bool {
    if !wait(|| read(EP0CSR) & SETUP != 0) || read(RXCOUNT0) != 8 {
        return false;
    }
    write(EPISR, 1);
    let first = read(FIFO0).to_le_bytes();
    let last = read(FIFO0).to_le_bytes();
    if expected[..4] != first || expected[4..] != last {
        return false;
    }
    write(EP0CSR, 64 | SETUP);
    if expected[1] == 6 {
        for packet in CONFIG.chunks(64) {
            for word in packet.chunks_exact(4) {
                write(
                    FIFO0,
                    u32::from_le_bytes([word[0], word[1], word[2], word[3]]),
                );
            }
            write(EP0CSR, 64 | TX_READY);
            if !wait(|| read(EP0CSR) & TX_READY == 0) {
                return false;
            }
            write(EPISR, 1);
        }
    }
    write(EP0CSR, 64 | DATA_END);
    true
}

// One aligned, terminating GPD per direction. Repost only after ownership
// returns to the CPU. Neither a frame nor its sender supplies any address.
struct Pipe {
    queue: usize,
    done: u32,
    gpd: usize,
    buffer: usize,
}

const TX: Pipe = Pipe {
    queue: 0x510,
    done: 1 << 1,
    gpd: 0x4200_0000,
    buffer: 0x4200_0800,
};
const RX: Pipe = Pipe {
    queue: 0x610,
    done: 1 << 17,
    gpd: 0x4200_0010,
    buffer: 0x4200_1000,
};

// Bellatrix queues a datagram that does not fit the RX descriptor, even
// across a disconnect. Consume oversized frames within the reserved DMA
// space, then reject them in finish() before copying anything to the reader.
const RX_CAPACITY: u32 = (DMA_END - RX.buffer) as u32;
const _: () = assert!(RX_CAPACITY <= u16::MAX as u32 && RX_CAPACITY >= MAX_FRAME as u32);

impl Pipe {
    fn start(&self, capacity: u32, length: u32) {
        let desc = [(capacity << 16) | IOC | HWO, 0, self.buffer as u32, length];
        write(self.queue, 4); // Q_STOP
        write(QISAR0, self.done);
        // SAFETY: dedicated aligned 16-byte slot, queue stopped.
        unsafe { write_volatile(self.gpd as *mut [u32; 4], desc) };
        barrier();
        write(self.queue + 4, self.gpd as u32);
        write(self.queue, 1); // Q_START
    }

    fn finish(&self, capacity: u32) -> Option<usize> {
        // SAFETY: QMU clears the ownership bit in the fixed DMA descriptor.
        if !wait(|| unsafe { read_volatile(self.gpd as *const u32) } & HWO == 0)
            || read(QISAR0) & self.done == 0
            || !online()
        {
            return None;
        }
        barrier();
        // SAFETY: the completed descriptor has returned to the CPU.
        let desc = unsafe { read_volatile(self.gpd as *const [u32; 4]) };
        write(self.queue, 4); // no DMA between synchronous calls
        write(QISAR0, self.done);
        if desc[..3] != [(capacity << 16) | IOC, 0, self.buffer as u32] {
            return None;
        }
        let length = desc[3] as usize;
        (14..=MAX_FRAME).contains(&length).then_some(length)
    }
}

fn online() -> bool {
    read(POWER) & CONNECT != 0
        && read(DEVICE_CONF) & 7 == 3
        && read(COMMON_ISR) & 4 == 0
        && read(LINK_ISR) & 1 == 0
        && read(QISAR1) == 0
}

pub(super) fn connect() -> bool {
    if !quiesce() {
        return false;
    }
    write(DEV_RST_CTRL, 0);
    write(EPIER, 1);
    write(LV1IER, 1);
    write(POWER, CONNECT);
    if !wait(|| read(COMMON_ISR) & 4 != 0) {
        stop();
        return false;
    }
    write(COMMON_ISR, 4);
    if !wait(|| read(LINK_ISR) & 1 != 0) {
        stop();
        return false;
    }
    write(LINK_ISR, 1);
    // Accept only this model's entire enumeration sequence, ending with
    // SET_ETHERNET_PACKET_FILTER on the control interface.
    if !online()
        || !setup([0, 5, 1, 0, 0, 0, 0, 0]) // set address
        || !setup([0x80, 6, 0, 2, 0, 0, 0, 2]) // read configuration
        || !setup([0, 9, 1, 0, 0, 0, 0, 0]) // set configuration
        || !setup([1, 11, 1, 0, 1, 0, 0, 0]) // data alternate 1
        || !setup([0x21, 0x43, 15, 0, 0, 0, 0, 0])
    {
        stop();
        return false;
    }
    for csr in [0x110, 0x210] {
        write(csr, (1 << 29) | 512); // EP1 DMA, high-speed max packet
        write(csr + 4, 0); // bulk
    }
    true
}

pub(super) fn receive(dst: &mut [u8; MAX_FRAME]) -> Option<usize> {
    if !online() {
        stop();
        return None;
    }
    // Do not post a speculative next receive while the importer is still
    // validating this frame. Q_START flushes queued network input.
    RX.start(RX_CAPACITY, 0);
    let Some(length) = RX.finish(RX_CAPACITY) else {
        stop();
        return None;
    };
    // SAFETY: validated extent, completed RX, caller owns separate storage.
    unsafe { copy_nonoverlapping(RX.buffer as *const u8, dst.as_mut_ptr(), length) };
    Some(length)
}

pub(super) fn send(src: &[u8]) -> bool {
    if !(14..=MAX_FRAME).contains(&src.len()) || !online() {
        stop();
        return false;
    }
    // SAFETY: synchronous send, fixed private TX window and bounded length.
    unsafe { copy_nonoverlapping(src.as_ptr(), TX.buffer as *mut u8, src.len()) };
    TX.start(0, src.len() as u32);
    if TX.finish(0) != Some(src.len()) {
        stop();
        return false;
    }
    true
}

fn quiesce() -> bool {
    if read(CAP_EPINFO) != 0x0808 {
        return false;
    }
    write(TX.queue, 4);
    write(RX.queue, 4);
    write(POWER, 0);
    write(EPIER, 0);
    write(LV1IER, 0);
    // In hw/arm/mt8113.c DEV_SW_RST synchronously cancels both timers
    // and clears all queue pointers, EP0 state and completion status.
    // The host socket survives, so the importer must check attempt IDs.
    write(DEV_RST_CTRL, 1);
    barrier();
    if read(TX.queue) != 0
        || read(RX.queue) != 0
        || read(POWER) != 0
        || read(QISAR0) != 0
        || read(QISAR1) != 0
    {
        return false;
    }
    // SAFETY: the stopped virtual controller no longer owns either GPD.
    // This entire 64 KiB scratch range is private to the USB transport.
    unsafe { write_bytes(TX.gpd as *mut u8, 0, DMA_END - TX.gpd) };
    barrier();
    true
}

pub(super) fn stop() -> bool {
    quiesce()
}
