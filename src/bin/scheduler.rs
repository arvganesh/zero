//! Single-CPU ARM32 executive. Only boot and masked exception handlers
//! access Kernel. All program counters outside those handlers run in USR.
use super::irq32::{SECOND, TIMEOUT as TIMER};
use super::{BLOCK, DEVICE_PAGE, FRAMES, Maps, RO, UART, USER_RW, XN, consume, epd, reader, touch};
use super::{RAM_BASE, RAM_INDEX};
use core::arch::asm;

#[cfg(feature = "high-ram")]
#[path = "high_map.rs"]
mod high_map;

// Separate from normal exit and terminal faults. This request exists only
// in the diskless Bellatrix reset experiment. The tag catches ABI mistakes.
#[cfg(feature = "sim-stock-return")]
pub(super) const RETURN_TAG: u32 = u32::from_le_bytes(*b"ZRET");

const READER: usize = 0;
const HASH: usize = 1;
const PANEL: usize = 2;
const INPUT: usize = 3;
const CARD: usize = 4;
pub(super) const HAS_CARD: bool = cfg!(all(feature = "amaro-book", not(feature = "ram-shelf")));
const DRIVER_COUNT: usize = CARD + HAS_CARD as usize;
const COUNT: usize = if cfg!(feature = "bellatrix-usb") {
    5
} else {
    DRIVER_COUNT
};
#[cfg(feature = "bellatrix-usb")]
const USB: usize = 4;
#[cfg(feature = "bellatrix-usb")]
const USB_TICKS: u64 = 70 * SECOND as u64;
const STACKS: [usize; 5] = [2, 3, 12, 13, 14];
const QUANTUM: u64 = SECOND as u64 / 500; // 2 ms
const SERVICE_TICKS: u64 = 2 * SECOND as u64;
const NEVER: u64 = u64::MAX;
const DEPTH: usize = 4;
const GIC: usize = 0x0c00_0000;
// MAIR slot 2, outer-shareable Normal non-cacheable. DMA buffers must
// never have a simultaneous cacheable CPU alias, including in a peer ASID.
const DMA_RAM: u64 = (BLOCK & !(3 << 8)) | (2 << 8) | (2 << 2) | XN | USER_RW;
pub(super) const TASK_BYTES: usize = core::mem::size_of::<Task>();

impl Maps {
    fn task(&mut self, id: usize) -> u64 {
        self.init(id == READER);
        // Privileged distributor access for the interrupt broker in every ASID.
        self.device_l2[GIC >> 21] = GIC as u64 | (DEVICE_PAGE & !2);
        if id >= PANEL {
            self.ram[RAM_INDEX + 3] = 0;
            let block = STACKS[id];
            self.ram[RAM_INDEX + block] =
                (RAM_BASE as u64 + ((block as u64) << 21)) | BLOCK | XN | USER_RW;
            if id != PANEL {
                self.ram[RAM_INDEX + 4..RAM_INDEX + 8].fill(0);
            }
        }
        if matches!(id, HASH | PANEL) {
            // The final 2 MiB block contains both the tail of the frame
            // pool and the sector exchange page. Map only frame pages.
            self.ram[RAM_INDEX + 7] = self.buffer_l3.as_ptr() as u64 | 3;
            for (page, entry) in self.buffer_l3.iter_mut().enumerate() {
                let addr = RAM_BASE + 0xe0_0000 + (page << 12);
                if addr < RAM_BASE + 0x80_0000 + inklab::BYTES {
                    *entry = addr as u64 | BLOCK | 3 | XN | USER_RW | RO;
                }
            }
        }
        let mmio = DEVICE_PAGE | USER_RW;
        match id {
            #[cfg(feature = "high-ram")]
            READER => {
                // The reader maps its frames as entire blocks, leaving this
                // private L3 table for the eight retained journal pages.
                // Normal-NC avoids dirty lines held across a modeled reset.
                use super::RETAINED_BASE as BASE;
                #[cfg(feature = "sim-toprgu")]
                {
                    let page = super::inherited::BASE;
                    self.device_l2[page >> 21] = self.input_l3.as_ptr() as u64 | 3;
                    self.input_l3[(page >> 12) & 511] = page as u64 | DEVICE_PAGE;
                }
                #[cfg(feature = "sim-journal")]
                {
                    self.serial_l3[255] = 0x110f_f000 | mmio;
                }
                self.ram[(BASE - 0x4000_0000) >> 21] = self.buffer_l3.as_ptr() as u64 | 3;
                for (page, entry) in self.buffer_l3[..8].iter_mut().enumerate() {
                    *entry = (BASE + (page << 12)) as u64 | DMA_RAM | 3;
                }
            }
            PANEL => {
                for page in [4usize, 6, 7, 8, 9, 10, 13] {
                    self.device_l3[page] = (epd::BASE + (page << 12)) as u64 | mmio;
                }
                for i in 0..2 {
                    self.ram[RAM_INDEX + 8 + i] = (epd::STAGING + (i << 21)) as u64 | DMA_RAM;
                }
                #[cfg(feature = "bellatrix-mdp")]
                {
                    self.device_l2[epd::MDP >> 21] = self.mdp_l3.as_ptr() as u64 | 3;
                    for page in [1usize, 7, 10] {
                        self.mdp_l3[page] = (epd::MDP + (page << 12)) as u64 | mmio;
                    }
                }
            }
            INPUT => {
                // The input task does not map the frame pool. Use its spare
                // L3 table to separate DMA from the cached stack and state.
                let block = STACKS[INPUT];
                self.ram[RAM_INDEX + block] = self.buffer_l3.as_ptr() as u64 | 3;
                for (page, entry) in self.buffer_l3.iter_mut().enumerate() {
                    let attrs = match page {
                        1 => DMA_RAM, // touch
                        2 if cfg!(feature = "bellatrix-power") => DMA_RAM,
                        2 | 3 => continue, // unused telemetry or stack guard
                        _ => BLOCK | XN | USER_RW,
                    };
                    *entry = (RAM_BASE + 0x1a0_0000 + (page << 12)) as u64 | attrs | 3;
                }
                self.device_l2[touch::EINT >> 21] = self.input_l3.as_ptr() as u64 | 3;
                #[cfg(feature = "sim-lid")]
                {
                    let addr = touch::GPIO;
                    self.input_l3[(addr >> 12) & 511] = addr as u64 | mmio | RO;
                }
                for addr in [touch::EINT, touch::I2C] {
                    self.input_l3[(addr >> 12) & 511] = addr as u64 | mmio;
                }
                #[cfg(feature = "bellatrix-power")]
                {
                    let addr = super::pmic::I2C;
                    self.input_l3[(addr >> 12) & 511] = addr as u64 | mmio;
                }
                #[cfg(feature = "bellatrix-cable")]
                {
                    let addr = super::detector::I2C;
                    self.serial_l3[(addr >> 12) & 511] = addr as u64 | mmio;
                }
                self.serial_l3[(touch::DMA >> 12) & 511] = (touch::DMA & !4095) as u64 | mmio;
                self.serial_l3[(UART as usize >> 12) & 511] |= USER_RW;
            }
            #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
            CARD => {
                self.device_l2[0x1120_0000 >> 21] = self.storage_l3.as_ptr() as u64 | 3;
                self.storage_l3[0x30] = 0x1123_0000 | mmio;
                self.ram[RAM_INDEX + 7] = self.buffer_l3.as_ptr() as u64 | 3;
                self.buffer_l3[511] = 0x40ff_f000 | BLOCK | 3 | XN | USER_RW;
            }
            #[cfg(feature = "bellatrix-usb")]
            USB => {
                // Reuse two private L3 tables. Neither the neighboring xHCI
                // page nor the card controller belongs to this ASID.
                self.device_l2[0x1120_0000 >> 21] = self.input_l3.as_ptr() as u64 | 3;
                for page in 0x11..0x14 {
                    self.input_l3[page] = (0x1120_0000 + (page << 12)) as u64 | mmio;
                }
                self.ram[16] = self.buffer_l3.as_ptr() as u64 | 3;
                for page in 0..16 {
                    self.buffer_l3[page] = (0x4200_0000 + (page << 12)) as u64 | DMA_RAM | 3;
                }
                self.shelf(super::book::BASE, true);
                self.shelf(super::book::APPEND_BASE, false);
            }
            _ => {}
        }
        #[cfg(feature = "bellatrix-cable")]
        if matches!(id, READER | USB) {
            // Separate read-only connector page with an unmapped DMA guard.
            let address = super::cable::PAGE;
            self.ram[(address - 0x4000_0000) >> 21] = self.buffer_l3.as_ptr() as u64 | 3;
            self.buffer_l3[(address >> 12) & 511] = address as u64 | DMA_RAM | RO | 3;
        }
        self.root.as_ptr() as u64 | (((id + 1) as u64) << 48)
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Frame {
    r: [u32; 16],
    psr: u32,
}
#[derive(Clone, Copy, PartialEq)]
enum State {
    Ready,
    Receive,
    Reply,
    Result,
    Sleep,
    Irq(IrqGroup),
    #[cfg(feature = "bellatrix-usb")]
    Retired,
}
#[repr(C)]
#[derive(Clone, Copy)]
struct Task {
    frame: Frame,
    table: u64,
    state: State,
    age: u8,
    until: u64,
    generation: u32,
    outstanding: u32,
    remaining: u64,
}
const _: () =
    assert!(core::mem::offset_of!(Task, table) == 72 && core::mem::offset_of!(Frame, psr) == 64);
impl Task {
    const EMPTY: Self = Self {
        frame: Frame {
            r: [0; 16],
            psr: 0x150,
        }, // USR, asynchronous abort and FIQ masked
        table: 0,
        state: State::Receive,
        age: 0,
        until: NEVER,
        generation: 0,
        outstanding: 0,
        remaining: 0,
    };
    fn reset(&mut self, id: usize) {
        let pc = match id {
            READER => reader as usize,
            HASH => hash as usize,
            PANEL => panel as usize,
            INPUT => input as usize,
            #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
            CARD => card as usize,
            #[cfg(feature = "bellatrix-usb")]
            USB => usb as usize,
            _ => unreachable!(),
        };
        self.frame = Self::EMPTY.frame;
        self.frame.r[15] = pc as u32;
        let base = RAM_BASE + (STACKS[id] << 21);
        self.frame.r[13] = (base + 0x200000) as u32;
        if id >= PANEL {
            // Boot runs with translation off. Restart runs under the faulting
            // task's own TTBR. Driver state occupies the first private page.
            unsafe {
                core::ptr::write_bytes(base as *mut u8, 0, 4096);
            }
        }
        self.state = if id == READER {
            State::Ready
        } else {
            State::Receive
        };
        self.until = NEVER;
        self.outstanding = 0;
        self.remaining = 0;
        self.age = 0;
    }
    fn deliver(&mut self, arg: u32) {
        // Only accepting a new job (or replaying a pure hash after a
        // restart) gives a service a fresh execution budget.
        self.remaining = SERVICE_TICKS;
        self.frame.r[0] = arg;
        self.frame.r[1] = self.generation;
        self.state = State::Ready;
    }
}

// A credit is reserved at submission until the matching result is collected.
// The kernel retains the active ticket until reply, allowing a pure hash retry.
struct Channel {
    tickets: [u8; DEPTH],
    replies: [u64; DEPTH],
    posted: usize,
    done: usize,
    taken: usize,
}
struct Kernel {
    tasks: [Task; COUNT],
    running: usize,
    watchdog: u64,
    timer_armed: bool,
    #[cfg(feature = "sim-toprgu")]
    inherited: super::inherited::Service,
    jobs: Channel,
    #[cfg(feature = "kernel-check")]
    preemptions: u32,
}

static mut MAPS: [Maps; COUNT] = [const { Maps::empty() }; COUNT];
static mut KERNEL: Kernel = Kernel {
    tasks: [Task::EMPTY; COUNT],
    running: 0,
    watchdog: NEVER,
    timer_armed: false,
    #[cfg(feature = "sim-toprgu")]
    inherited: super::inherited::Service::AwaitHome,
    jobs: Channel {
        tickets: [0; DEPTH],
        replies: [0; DEPTH],
        posted: 0,
        done: 0,
        taken: 0,
    },
    #[cfg(feature = "kernel-check")]
    preemptions: 0,
};

pub(super) unsafe fn start() -> ! {
    unsafe {
        let kernel = &raw mut KERNEL;
        let maps = &raw mut MAPS;
        let k = &mut *kernel;
        let tables = &mut *maps;
        for (id, task) in k.tasks.iter_mut().enumerate() {
            task.table = tables[id].task(id);
            task.reset(id);
        }
        #[cfg(feature = "high-ram")]
        for (id, table) in tables.iter().enumerate() {
            if !high_map::valid(table, id, k.tasks[id].table) {
                halt(255, 10, 0);
            }
        }
        asm!("b enter",in("r0") &k.tasks[READER],in("r1") &k.tasks[HASH],options(noreturn));
    }
}

// A level source is enabled only for the duration of its owner's wait.
// Mask it before dropping GIC priority. The driver clears the peripheral
// before SVC 10, and cannot arm a second wait until that acknowledgement.
// Save the validated lines in the wait state. A single line occupies both
// slots, so it uses the same one-bank write as a pair of adjacent lines.
#[derive(Clone, Copy, PartialEq)]
struct IrqGroup(u16, u16);
impl IrqGroup {
    fn single(irq: u16) -> Self {
        Self(irq, irq)
    }

    fn for_wait(id: usize, filter: u32) -> Option<Self> {
        Some(match (id, filter) {
            (PANEL, 204) => Self::single(204),
            (PANEL, 0) => Self(215, 216),
            (INPUT, 149) => Self::single(149),
            (INPUT, 56) => Self::single(56), // UART only when touch is offline
            (INPUT, 0) => Self(56, 118),
            #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
            (CARD, 0) => Self::single(52),
            _ => return None,
        })
    }

    fn contains(self, line: u32) -> bool {
        line == u32::from(self.0) || line == u32::from(self.1)
    }

    fn set_enabled(self, enable: bool) {
        let base = GIC + if enable { 0x100 } else { 0x180 };
        let reg = |irq: u16| (base + 4 * usize::from(irq / 32)) as *mut u32;
        let bit = |irq: u16| 1u32 << (irq % 32);
        let Self(a, b) = self;
        // SAFETY: assigned SPIs only. GICD enable/disable registers are
        // write-one, so lines in one bank can change in a single write.
        unsafe {
            if reg(a) == reg(b) {
                reg(a).write_volatile(bit(a) | bit(b));
            } else {
                reg(a).write_volatile(bit(a));
                reg(b).write_volatile(bit(b));
            }
            asm!("dsb sy", "isb", options(nostack));
        }
    }
}
fn put(byte: u32) {
    let uart = UART as *mut u32;
    // A stalled transmitter must not wedge the masked scheduler. This
    // independent poll cap also applies when the virtual clock is stuck.
    for _ in 0..65_536 {
        // SAFETY: the UART status register is mapped in every kernel ASID.
        if unsafe { uart.add(5).read_volatile() } & 32 != 0 {
            // SAFETY: the transmitter is ready for this one byte.
            unsafe { uart.write_volatile(byte & 255) };
            return;
        }
        core::hint::spin_loop();
    }
    halt(255, 7, 0)
}
#[cfg(all(feature = "bellatrix-usb", not(feature = "bellatrix-cable")))]
pub(super) fn import_failed() -> ! {
    for &byte in b"USB import failed\n" {
        put(byte as u32);
    }
    halt(255, 9, 0)
}

fn halt(task: usize, cause: u32, generation: u32) -> ! {
    let info = generation << 16 | (task as u32) << 8 | cause;
    // SAFETY: terminal_fault receives only a bounded diagnostic word and
    // never returns. The assembly handler uses no guest-supplied pointers.
    unsafe { asm!("b terminal_fault", in("r0") info, options(noreturn)) }
}

impl Kernel {
    #[inline(never)]
    fn set_timer(&mut self, at: u64) {
        let enable = at != NEVER;
        if !enable && !self.timer_armed {
            return;
        }
        // SAFETY: the boot self-test leaves CNTV_CTL disabled. Only the
        // masked scheduler writes this timer after entering user mode.
        unsafe {
            if enable {
                // Absolute compare avoids drift and signed TVAL overflow.
                asm!(
                    "mcrr p15, 3, {lo}, {hi}, c14",
                    lo = in(reg) at as u32, hi = in(reg) (at >> 32) as u32,
                    options(nostack)
                );
            }
            if enable != self.timer_armed {
                asm!("mcr p15, 0, {}, c14, c3, 1", in(reg) u32::from(enable), options(nostack));
            }
            asm!("isb", options(nostack));
        }
        self.timer_armed = enable;
    }

    fn feed(&mut self) {
        let c = &self.jobs;
        if c.done != c.posted && self.tasks[HASH].state == State::Receive {
            self.tasks[HASH].deliver(c.tickets[c.done % DEPTH] as u32);
        }
    }
    fn take(&mut self) {
        let c = &mut self.jobs;
        let t = &mut self.tasks[READER];
        if c.done == c.taken {
            t.state = State::Result;
        } else {
            let value = c.replies[c.taken % DEPTH];
            c.taken = c.taken.wrapping_add(1);
            t.frame.r[0] = value as u32;
            t.frame.r[1] = (value >> 32) as u32;
            t.state = State::Ready;
        }
    }
    fn call(&mut self, id: usize, arg: u32) {
        assert!(self.tasks[id].state == State::Receive);
        self.tasks[id].deliver(arg);
        self.tasks[READER].state = State::Reply;
    }
    fn reply(&mut self, value: u32) {
        assert!(self.tasks[READER].state == State::Reply);
        self.tasks[self.running].state = State::Receive;
        self.tasks[READER].frame.r[0] = value;
        self.tasks[READER].state = State::Ready;
    }
    #[cfg(feature = "bellatrix-usb")]
    fn finish_usb(&mut self, success: bool) {
        if !success {
            // The service may have faulted after writing the shelf magic.
            // We still have its writable ASID and the reader is blocked.
            unsafe {
                core::ptr::write_bytes(
                    super::book::APPEND_BASE as *mut u8,
                    0,
                    super::book::CAPACITY,
                );
            }
        }
        super::irq32::barrier();
        self.reply(u32::from(success));
        self.tasks[USB].state = State::Retired;
    }
    fn restart(&mut self, reason: u32) {
        let id = self.running;
        #[cfg(feature = "bellatrix-usb")]
        if id == USB {
            // Never replay an import after a fault, including a late reply.
            // Reset the simulated QMU while its private mappings are active.
            let _ = super::usb_ecm::stop();
            self.finish_usb(false);
            return;
        }
        let t = &mut self.tasks[id];
        if id == READER || t.generation >= 3 {
            halt(id, reason, t.generation)
        }
        for byte in [
            b'\n',
            b'!',
            b'S',
            b'0' + id as u8,
            b'/',
            b'0' + reason as u8,
            b'\n',
        ] {
            put(byte as u32);
        }
        t.generation += 1;
        t.reset(id);
        if id == HASH {
            self.feed();
        } else {
            // A device operation may already have taken effect. Never replay
            // it. Report a failed request and accept a fresh call.
            self.reply(u32::MAX);
        }
    }
    fn svc(&mut self, op: u32) {
        let id = self.running;
        let t = &mut self.tasks[id];
        let a = t.frame.r[0];
        let b = t.frame.r[1];
        match (id, op) {
            (HASH, 0) => {
                let c = &mut self.jobs;
                c.replies[c.done % DEPTH] = a as u64 | ((b as u64) << 32);
                c.done = c.done.wrapping_add(1);
                t.state = State::Receive;
                self.feed();
                if self.tasks[READER].state == State::Result {
                    self.take();
                }
            }
            (READER, 1) => put(a),
            (READER, 2) => unsafe { asm!("b shutdown", options(noreturn)) },
            #[cfg(feature = "sim-stock-return")]
            (READER, 19) if a == RETURN_TAG && b == !RETURN_TAG => {
                // SAFETY: masked SVC context in the virtual ARM32 kernel.
                // The reader completed its final display transaction. PSCI
                // SYSTEM_RESET is terminal. A return signals a kernel fault.
                unsafe {
                    asm!(
                        ".arch_extension sec",
                        "dsb sy",
                        "smc #0",
                        "movw r0, #0xff13",
                        "b terminal_fault",
                        in("r0") 0x8400_0009u32,
                        in("r1") 0u32, in("r2") 0u32, in("r3") 0u32,
                        options(noreturn)
                    )
                }
            }
            (READER, 3 | 5 | 7) => self.call(INPUT, op),
            (READER, 8) => {
                #[cfg(feature = "sim-toprgu")]
                self.inherited.event(false);
                self.call(INPUT, touch::idle_wait(a));
            }
            #[cfg(feature = "sim-toprgu")]
            (READER, 21) if a == super::inherited::TAG && b == !a => self.inherited.event(true),
            #[cfg(feature = "reading-room")]
            (READER, 20) => self.call(INPUT, touch::WAKE_BOUNDARY),
            #[cfg(feature = "bellatrix-power")]
            (READER, 17) => match a {
                #[cfg(feature = "bellatrix-cable")]
                super::detector::SAMPLE => self.call(INPUT, a),
                super::pmic::STATUS | super::pmic::VOLTAGE => self.call(INPUT, a),
                _ => t.frame.r[0] = u32::MAX,
            },
            (READER, 4) => self.call(PANEL, a),
            #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
            (READER, 6) => self.call(CARD, a),
            #[cfg(feature = "bellatrix-usb")]
            (READER, 18) => {
                if self.tasks[USB].state == State::Receive {
                    self.call(USB, a);
                    self.tasks[USB].remaining = USB_TICKS;
                } else {
                    self.tasks[READER].frame.r[0] = 0;
                }
            }
            #[cfg(feature = "bellatrix-usb")]
            (USB, 11) => self.finish_usb(a == 1),
            (PANEL..=CARD, 9) if t.outstanding == 0 => {
                let Some(group) = IrqGroup::for_wait(id, b) else {
                    return self.restart(5);
                };
                t.state = State::Irq(group);
                if a != 0 {
                    t.until = inklab::counter() + a as u64;
                }
                group.set_enabled(true);
            }
            (PANEL..=CARD, 10) if a != 0 && t.outstanding == a => t.outstanding = 0,
            (PANEL..=CARD, 11) if t.outstanding == 0 => self.reply(a),
            (READER, 12) => {
                let c = &mut self.jobs;
                let ok = c.posted.wrapping_sub(c.taken) < DEPTH
                    && a <= 255
                    && (a == super::PING as u32
                        || (a as usize & 127)
                            < inklab::BYTES
                                / if a & 128 != 0 {
                                    inklab::packed::LEN
                                } else {
                                    inklab::SIZE
                                });
                t.frame.r[0] = u32::from(ok);
                if ok {
                    c.tickets[c.posted % DEPTH] = a as u8;
                    c.posted = c.posted.wrapping_add(1);
                    self.feed();
                }
            }
            (READER, 13) if self.jobs.posted != self.jobs.taken => self.take(),
            (_, 14) if id < DRIVER_COUNT => {
                t.until = inklab::counter() + a as u64;
                t.state = State::Sleep;
            }
            #[cfg(feature = "kernel-check")]
            (READER, 15) => t.frame.r[0] = self.preemptions,
            #[cfg(feature = "kernel-check")]
            (READER, 16) if (PANEL..DRIVER_COUNT).contains(&(a as usize)) => {
                self.call(a as usize, 0xffff_fffe)
            }
            _ => self.restart(5),
        }
    }
    fn interrupt(&mut self) {
        let line: u32;
        unsafe { asm!("mrc p15, 0, {}, c12, c12, 0",out(reg) line,options(nostack)) }
        if line >= 1020 {
            return;
        }
        if line == TIMER {
            self.set_timer(NEVER);
            #[cfg(feature = "kernel-check")]
            if self.tasks[self.running].state == State::Ready
                && self.tasks[HASH].state == State::Ready
                && self.running == READER
            {
                self.preemptions += 1;
            }
        } else {
            // Only drivers can wait for an IRQ. Skip unrelated saved frames.
            for t in &mut self.tasks[PANEL..] {
                if let State::Irq(group) = t.state
                    && group.contains(line)
                {
                    group.set_enabled(false);
                    t.outstanding = line;
                    t.until = NEVER;
                    t.frame.r[0] = line;
                    t.state = State::Ready;
                    break;
                }
            }
        }
        unsafe { asm!("mcr p15, 0, {}, c12, c12, 1","isb",in(reg) line,options(nostack)) }
    }
    fn schedule(&mut self) -> *const Task {
        loop {
            let now = inklab::counter();
            let mut next = NEVER;
            let mut choice = None;
            let mut score = 0;
            let mut ready = 0;
            for offset in 1..=COUNT {
                let id = (self.running + offset) % COUNT;
                let t = &mut self.tasks[id];
                #[cfg(feature = "bellatrix-usb")]
                if t.state == State::Retired {
                    continue;
                }
                if now >= t.until {
                    if let State::Irq(group) = t.state {
                        group.set_enabled(false);
                        t.frame.r[0] = TIMER;
                    }
                    t.state = State::Ready;
                    t.until = NEVER;
                }
                next = next.min(t.until);
                if t.state == State::Ready {
                    ready += 1;
                    // Driver latency first, then reader, then hash work.
                    // Waiting tasks age past higher priorities in two turns.
                    let rank = [2, 1, 3, 3, 3][id] + t.age;
                    if rank > score {
                        score = rank;
                        choice = Some(id);
                    }
                    t.age = (t.age + 1).min(4);
                }
            }
            if let Some(id) = choice {
                if ready > 1 {
                    next = next.min(now + QUANTUM);
                }
                // Resume the request's remaining budget after preemption,
                // sleep or a device wait. Charge only scheduled intervals.
                self.watchdog = if id == READER {
                    NEVER
                } else {
                    now.saturating_add(self.tasks[id].remaining)
                };
                self.set_timer(next.min(self.watchdog));
                self.running = id;
                self.tasks[id].age = 0;
                return &self.tasks[id];
            }
            // IRQs remain masked in CPSR, so no lost wake between checking
            // readiness and WFI. An enabled pending GIC line wakes the CPU.
            self.set_timer(next);
            unsafe { asm!("dsb sy", "wfi", options(nostack)) }
            self.interrupt();
        }
    }
}

#[unsafe(no_mangle)]
unsafe extern "C" fn dispatch(frame: *const Frame, reason: u32) -> *const Task {
    // SAFETY: single CPU, IRQs masked. Vector stub saved the full USR bank.
    let kernel = &raw mut KERNEL;
    let k = unsafe { &mut *kernel };
    let f = unsafe { frame.read() };
    k.tasks[k.running].frame = f;
    if k.running != READER {
        k.tasks[k.running].remaining = k.watchdog.saturating_sub(inklab::counter());
    }
    if reason == 1 {
        // Always acknowledge the interrupt, including the one that expired
        // a service request. Never dispatch a late reply from that request.
        k.interrupt();
    }
    if k.running != READER && k.tasks[k.running].remaining == 0 {
        k.restart(6);
    } else {
        match reason {
            0 if f.psr & 32 == 0
                && (RAM_BASE as u32 + 4..=RAM_BASE as u32 + 0x20_0000).contains(&f.r[15]) =>
            {
                let op = unsafe { ((f.r[15] - 4) as *const u32).read() } & 0xffffff;
                k.svc(op);
            }
            0 => k.restart(5),
            1 => {}
            _ => k.restart(reason),
        }
    }
    k.schedule()
}

// USR endpoints. The register-only protocol never dereferences a caller's pointer.
pub(super) fn post(ticket: u8) -> bool {
    let mut status = ticket as u32;
    unsafe { asm!("svc #12",inout("r0") status,options(nostack)) }
    status == 1
}
pub(super) fn collect() -> u64 {
    let (lo, hi): (u32, u32);
    unsafe { asm!("svc #13",out("r0") lo,out("r1") hi,options(nostack)) }
    lo as u64 | ((hi as u64) << 32)
}
extern "C" fn hash(mut slot: u32, generation: u32) -> ! {
    #[cfg(feature = "kernel-check")]
    if generation == 0 {
        denied(0x4040_0000);
    }
    let _ = generation;
    loop {
        // Reader retains each submitted frame unchanged until collection.
        let result = consume(slot as u8, unsafe { &*FRAMES }).expect("ticket");
        unsafe {
            asm!("svc #0",inout("r0") result as u32=>slot,inout("r1") (result>>32) as u32=>_,options(nostack))
        }
    }
}
fn serve(mut arg: u32, mut generation: u32, service: fn(u32, u32) -> u32) -> ! {
    loop {
        #[cfg(feature = "kernel-check")]
        if arg == 0xffff_fffe {
            match generation {
                0 => denied(0x4020_0000),
                // Probe a peer controller after this driver has run normally.
                1 => denied(
                    if core::ptr::fn_addr_eq(service, epd::hwtcon_service as fn(u32, u32) -> u32) {
                        0x1123_0000
                    } else {
                        0x1400_d000
                    },
                ),
                _ if core::ptr::fn_addr_eq(
                    service,
                    touch::input_service as fn(u32, u32) -> u32,
                ) =>
                {
                    // Keep every burst well below the full watchdog interval.
                    for _ in 0..16 {
                        let start = inklab::counter();
                        while inklab::counter() - start < SERVICE_TICKS / 8 {
                            core::hint::spin_loop();
                        }
                        unsafe { asm!("svc #14", in("r0") 0u32, options(nostack)) }
                    }
                    // Failing to expire produces a different cause.
                    unsafe { asm!("udf #0", options(noreturn)) }
                }
                #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
                _ if core::ptr::fn_addr_eq(
                    service,
                    super::msdc::storage_service as fn(u32, u32) -> u32,
                ) =>
                {
                    // Time spent sleeping must not consume the compute budget.
                    unsafe {
                        asm!("svc #14", in("r0") 29_250_000u32, options(nostack));
                        asm!("svc #11", inout("r0") 123u32 => arg, out("r1") generation, options(nostack));
                    }
                    continue;
                }
                _ => loop {
                    core::hint::spin_loop();
                },
            }
        }
        let value = service(arg, generation);
        unsafe { asm!("svc #11",inout("r0") value=>arg,out("r1") generation,options(nostack)) }
    }
}
extern "C" fn panel(arg: u32, generation: u32) -> ! {
    serve(arg, generation, epd::hwtcon_service)
}
extern "C" fn input(arg: u32, generation: u32) -> ! {
    serve(arg, generation, touch::input_service)
}
#[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
extern "C" fn card(arg: u32, generation: u32) -> ! {
    serve(arg, generation, super::msdc::storage_service)
}

#[cfg(feature = "bellatrix-usb")]
extern "C" fn usb(attachment: u32) -> ! {
    let ok = super::usb_shelf::append(attachment);
    // SAFETY: this one-shot driver's reply retires its context permanently.
    unsafe { asm!("svc #11", "udf #0", in("r0") u32::from(ok), options(noreturn)) }
}

// This build deliberately faults user tasks. It is never selected by a normal boot.
#[cfg(feature = "kernel-check")]
fn denied(address: u32) -> ! {
    // A real data abort must occur. A successful load follows a distinct
    // undefined-instruction path, which fails the host's cause check.
    unsafe { asm!("ldr r1, [r0]", "udf #0", in("r0") address,options(noreturn)) }
}

#[cfg(feature = "kernel-check")]
pub(super) fn check(console: &mut super::Reader) {
    use core::fmt::Write;
    use inklab::bench::{PING, PONG};
    // No SVC within this loop. Only a timer can schedule the hash worker.
    assert!(post(PING));
    let start = inklab::counter();
    while inklab::counter() - start < 130_000 {
        core::hint::spin_loop();
    }
    let preempted: u32;
    unsafe { asm!("svc #15",out("r0") preempted,options(nostack)) }
    assert!(preempted > 0);
    assert_eq!(collect(), PONG);
    let _ = writeln!(console, "PASS timer preemption and hash retry");
    // Fill all credits. A completed but uncollected reply still holds one.
    for _ in 0..8 {
        for ticket in [PING, 0, PING, 128] {
            assert!(post(ticket));
        }
        assert!(!post(PING));
        for ticket in [PING, 0, PING, 128] {
            assert_eq!(collect(), consume(ticket, unsafe { &*FRAMES }).unwrap());
        }
    }
    assert!(!post(127));
    let _ = writeln!(console, "PASS async FIFO and backpressure");
    let start = inklab::counter();
    unsafe { asm!("svc #14",in("r0") 65_000u32,options(nostack)) }
    assert!(inklab::counter() - start >= 65_000);
    let _ = writeln!(console, "PASS sleeping task");
    for driver in PANEL..DRIVER_COUNT {
        let status: u32;
        unsafe { asm!("svc #16",inout("r0") driver as u32=>status,options(nostack)) }
        assert_eq!(status, u32::MAX);
    }
    let _ = writeln!(console, "PASS driver fault containment");
}

#[cfg(feature = "kernel-check")]
pub(super) fn check_live_drivers(console: &mut super::Reader) {
    use core::fmt::Write;
    for driver in (PANEL..DRIVER_COUNT).chain([PANEL]) {
        let status: u32;
        unsafe { asm!("svc #16",inout("r0") driver as u32=>status,options(nostack)) }
        assert_eq!(status, u32::MAX);
    }
    let _ = writeln!(console, "PASS live service restart and watchdog");
    let status: u32;
    unsafe { asm!("svc #16", inout("r0") INPUT as u32 => status, options(nostack)) }
    assert_eq!(status, u32::MAX);
    let _ = writeln!(console, "PASS watchdog across service yields");
    #[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
    {
        let status: u32;
        let start = inklab::counter();
        unsafe { asm!("svc #16", inout("r0") CARD as u32 => status, options(nostack)) }
        assert_eq!(status, 123);
        assert!(inklab::counter() - start >= 29_250_000);
        let _ = writeln!(console, "PASS sleeping service keeps its budget");
    }
}
