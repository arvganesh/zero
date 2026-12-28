#![no_std]
#![no_main]
//! QEMU virt or Amaro. ARM32 task kernel or AArch64 benchmark.
use core::{
    arch::{asm, global_asm},
    cell::Cell,
    fmt::{self, Write},
    panic::PanicInfo,
};
#[cfg(target_arch = "aarch64")]
use inklab::epd;
use inklab::{Device, Frames, RAM_BASE, bench::PING, consume, packed};
#[cfg(target_arch = "arm")]
mod hwtcon;
#[cfg(target_arch = "arm")]
use hwtcon as epd;

#[cfg(target_arch = "arm")]
mod ao5_fdt;
#[cfg(feature = "amaro-book")]
#[cfg_attr(feature = "ram-shelf", path = "ram_shelf.rs")]
mod book;
#[cfg(feature = "sim-boot-watch")]
mod boot_ack;
#[cfg(feature = "sim-toprgu")]
mod inherited;
#[cfg(all(feature = "sim-toprgu", feature = "sim-boot-watch"))]
compile_error!("sim-toprgu uses the inherited timer alone");
#[cfg(target_arch = "arm")]
mod entry_check;
#[cfg(target_arch = "arm")]
mod fdt;
#[cfg(target_arch = "arm")]
mod irq32;
#[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
mod msdc;
#[cfg(all(feature = "amaro-book", not(feature = "ram-shelf")))]
mod msdc_pio;
#[cfg(feature = "bellatrix-power")]
mod pmic;
#[cfg(all(
    feature = "sim-lid",
    any(
        feature = "sim-journal",
        feature = "sim-stock-return",
        feature = "sim-read-only"
    )
))]
compile_error!("sim-lid is a separate diskless Bellatrix reader");
#[cfg(feature = "reading-room")]
mod room;
#[cfg(feature = "reading-room")]
mod room_ink;
#[cfg(target_arch = "arm")]
mod scheduler;
#[cfg(all(feature = "amaro-book", not(target_arch = "arm")))]
compile_error!("The book reader requires ARM32");
// The native RAM reader works with either simulator display. Selecting
// Bellatrix changes the display driver only and keeps storage disabled.
#[cfg(all(
    feature = "ao5-inspect",
    any(
        feature = "reading-room",
        feature = "kernel-check",
        feature = "bellatrix-mdp"
    )
))]
compile_error!("The simulated GPT inspection requires the dedicated ARM32 card profile");
#[cfg(all(feature = "ram-shelf", feature = "ko-service"))]
compile_error!("ram-shelf requires the native simulator reader without ko-service");
#[cfg(all(feature = "amaro-iova", feature = "bellatrix-mdp"))]
compile_error!("amaro-iova uses the translated amaro32 controller only");
#[cfg(target_arch = "arm")]
mod touch;
#[cfg(all(
    feature = "high-ram",
    any(
        feature = "amaro-iova",
        all(feature = "bellatrix-power", not(feature = "sim-live-power")),
        feature = "bellatrix-usb",
        all(
            feature = "bellatrix-mdp",
            feature = "sim-journal",
            not(feature = "sim-live-journal")
        ),
        feature = "kernel-check"
    )
))]
compile_error!("unsupported high-ram profile, use sim-live-journal or sim-live-power");
#[cfg(feature = "bellatrix-cable")]
mod cable;
#[cfg(feature = "bellatrix-cable")]
mod detector;
#[cfg(feature = "bellatrix-usb")]
mod usb_ecm;
#[cfg(feature = "bellatrix-usb")]
mod usb_shelf;

#[cfg(all(target_arch = "arm", not(feature = "amaro")))]
compile_error!("ARM32 requires the amaro board feature");
#[cfg(target_arch = "arm")]
global_asm!(
    include_str!("entry_guard.S"),
    include_str!("switch32.S"),
    ".global __zero_ram_delta",
    ".equ __zero_ram_delta, ram_delta",
    ram_delta = const RAM_BASE - 0x4000_0000,
    uart = const UART,
    ram_shelf = const cfg!(feature = "ram-shelf") as u8,
    pmic_dma = const cfg!(feature = "bellatrix-power") as u8,
    has_card = const scheduler::HAS_CARD as u8,
    has_store = const cfg!(feature = "sim-journal") as u8,
    inherited = const cfg!(feature = "sim-toprgu") as u8,
    high_mdp = const cfg!(all(feature = "high-ram", feature = "bellatrix-mdp")) as u8,
    has_cable = const cfg!(feature = "bellatrix-cable") as u8,
    has_usb = const cfg!(feature = "bellatrix-usb") as u8,
    task_bytes = const scheduler::TASK_BYTES,
);
#[cfg(target_arch = "aarch64")]
global_asm!(include_str!("switch.S"), uart = const UART, amaro = const cfg!(feature = "amaro") as u8);

// Retained feature identity for the offline artifact check, including stripped ELFs.
// It identifies the build profile only and provides no authenticity guarantee.
#[cfg(target_arch = "arm")]
global_asm!(
    r#".pushsection .rodata.zero_build,"aR",%progbits
    .ascii "ZERO-AO5-V1:"
    .byte {features}
    .if {high}
    .ascii "ZERO-HIGH-RAM"
    .if {store}
    .ascii "ZERO-SIM-NVM"
    .endif
    .endif
    .if {inspect}
    .ascii "ZERO-GPT-RO"
    .endif
    .if {translated}
    .ascii "ZERO-DMA-IOVA"
    .endif
    .if {features} == 207
    .ascii "ZERO-MDP-Y8"
    .if {lid}
    .ascii "ZERO-SIM-LID"
    .endif
    .if {stock_return}
    .ascii "ZERO-SIM-RETURN"
    .if {rgu}
    .ascii "ZERO-SIM-TOPRGU"
    .endif
    .if {boot_watch}
    .ascii "ZERO-SIM-BOOT-WATCH"
    .if {live_watch}
    .ascii "ZLIVv1!!"
    .if {live_journal}
    .ascii "ZJRNv1!!"
    .if {live_power}
    .ascii "ZPWRv1!!"
    .endif
    .endif
    .endif
    .endif
    .endif
    .if {usb}
    .ascii "ZERO-USB-ECM"
    .if {cable}
    .ascii "ZERO-CABLE-RO"
    .endif
    .endif
    .if {power}
    .ascii "ZERO-PMIC-RO"
    .endif
    .endif
    .popsection"#,
    rgu = const cfg!(feature="sim-toprgu") as u8,
    stock_return = const cfg!(feature="sim-stock-return") as u8,
    boot_watch = const cfg!(feature="sim-boot-watch") as u8,
    live_watch = const cfg!(feature="sim-live-watch") as u8,
    live_journal = const cfg!(feature="sim-live-journal") as u8,
    live_power = const cfg!(feature="sim-live-power") as u8,
    lid = const cfg!(feature="sim-lid") as u8,
    store = const cfg!(feature="sim-journal") as u8,
    high = const cfg!(feature="high-ram") as u8,
    cable = const cfg!(feature="bellatrix-cable") as u8,
    usb = const cfg!(feature="bellatrix-usb") as u8,
    power = const cfg!(feature="bellatrix-power") as u8,
    inspect = const cfg!(feature="ao5-inspect") as u8,
    translated = const cfg!(feature="amaro-iova") as u8,
    features = const (cfg!(feature="amaro") as u8
        | (cfg!(feature="amaro-reader") as u8)<<1
        | (cfg!(feature="amaro-book") as u8)<<2
        | (cfg!(feature="reading-room") as u8)<<3
        | (cfg!(feature="ko-service") as u8)<<4
        | (cfg!(feature="kernel-check") as u8)<<5
        | (cfg!(feature="bellatrix-mdp") as u8)<<6
        | (cfg!(feature="ram-shelf") as u8)<<7)
);

// The L2 table spans the full physical GiB even for a shifted image.
const RAM_INDEX: usize = (RAM_BASE - 0x4000_0000) >> 21;
#[cfg(feature = "high-ram")]
const RETAINED_BASE: usize = 0x4980_0000;
const FRAMES: *mut Frames = (RAM_BASE + 0x0080_0000) as *mut Frames;
const _: () = assert!(inklab::BYTES <= 8 * 1024 * 1024);
const USER_RW: u64 = 1 << 6;
const RO: u64 = 1 << 7;
const XN: u64 = 3 << 53;
const BLOCK: u64 = 1 | (3 << 8) | (1 << 10) | (1 << 11); // inner-shareable, AF, non-global
const UART: u64 = if cfg!(feature = "amaro") {
    0x1100_2000
} else {
    0x0900_0000
};
// L3 page (0b11), execute-never, MAIR index 1 (Device-nGnRE in switch.S).
const DEVICE_PAGE: u64 = BLOCK | 0b11 | XN | (1 << 2);

#[repr(C, align(4096))]
struct Maps {
    root: [u64; 512],
    ram: [u64; 512],
    device_l2: [u64; 512],
    device_l3: [u64; 512],
    serial_l3: [u64; 512],
    #[cfg(target_arch = "arm")]
    input_l3: [u64; 512],
    #[cfg(all(
        target_arch = "arm",
        feature = "amaro-book",
        not(feature = "ram-shelf")
    ))]
    storage_l3: [u64; 512],
    #[cfg(target_arch = "arm")]
    buffer_l3: [u64; 512],
    #[cfg(feature = "bellatrix-mdp")]
    mdp_l3: [u64; 512],
}
impl Maps {
    #[cfg(feature = "ram-shelf")]
    fn shelf(&mut self, start: usize, read_only: bool) {
        let attrs = BLOCK | XN | USER_RW | if read_only { RO } else { 0 };
        for base in (start..start + book::CAPACITY).step_by(1 << 21) {
            self.ram[(base - 0x4000_0000) >> 21] = base as u64 | attrs;
        }
    }

    const fn empty() -> Self {
        Self {
            root: [0; 512],
            ram: [0; 512],
            device_l2: [0; 512],
            device_l3: [0; 512],
            serial_l3: [0; 512],
            #[cfg(target_arch = "arm")]
            input_l3: [0; 512],
            #[cfg(all(
                target_arch = "arm",
                feature = "amaro-book",
                not(feature = "ram-shelf")
            ))]
            storage_l3: [0; 512],
            #[cfg(target_arch = "arm")]
            buffer_l3: [0; 512],
            #[cfg(feature = "bellatrix-mdp")]
            mdp_l3: [0; 512],
        }
    }

    fn init(&mut self, reader: bool) -> u64 {
        // UART shares the display L2 entry only on virt.
        self.root[0] = self.device_l2.as_ptr() as u64 | 3;
        let display = epd::BASE >> 21;
        let serial = UART as usize >> 21;
        self.device_l2[display] = self.device_l3.as_ptr() as u64 | 3;
        let pages = if serial == display {
            &mut self.device_l3
        } else {
            self.device_l2[serial] = self.serial_l3.as_ptr() as u64 | 3;
            &mut self.serial_l3
        };
        pages[(UART as usize >> 12) & 511] = UART | DEVICE_PAGE;
        #[cfg(target_arch = "aarch64")]
        if reader {
            // L3[0xC0] is accessible at EL0 only in the submitting task.
            self.device_l3[(epd::BASE >> 12) & 0x1ff] = epd::BASE as u64 | DEVICE_PAGE | USER_RW;
        }
        self.root[1] = self.ram.as_ptr() as u64 | 3;
        self.ram[RAM_INDEX] = RAM_BASE as u64 | BLOCK | USER_RW | RO; // shared immutable image
        self.ram[RAM_INDEX + 1] = (RAM_BASE + 0x20_0000) as u64 | BLOCK | XN; // private kernel
        #[cfg(feature = "ko-service")]
        if reader {
            self.ram[128] = 0x5000_0000 | BLOCK | XN | USER_RW;
            self.ram[129] = 0x5020_0000 | BLOCK | XN | USER_RW;
        }
        #[cfg(feature = "ram-shelf")]
        if reader {
            self.shelf(book::BASE, true);
            #[cfg(feature = "bellatrix-usb")]
            self.shelf(book::APPEND_BASE, true);
        }
        let stack = if reader { 2 } else { 3 };
        self.ram[RAM_INDEX + stack] =
            (RAM_BASE as u64 + ((stack as u64) << 21)) | BLOCK | XN | USER_RW;
        for i in 4..8 {
            self.ram[RAM_INDEX + i] = (RAM_BASE as u64 + ((i as u64) << 21))
                | BLOCK
                | XN
                | USER_RW
                | if reader { 0 } else { RO };
        }
        self.root.as_ptr() as u64 | (if reader { 1 } else { 2 } << 48)
    }
}

#[cfg(target_arch = "aarch64")]
mod legacy {
    use super::*;
    #[repr(C, align(16))]
    struct Context {
        peer: u64,
        table: u64,
        pc: u64,
        sp: u64,
        status: u64,
        fpcr: u64,
        fpsr: u64,
        reserved: u64,
        x: [u64; 30],
        q: [u128; 32],
    }
    const _: () = assert!(core::mem::offset_of!(Context, q) == 304);
    impl Context {
        const fn empty() -> Self {
            Self {
                peer: 0,
                table: 0,
                pc: 0,
                sp: 0,
                status: 0,
                fpcr: 0,
                fpsr: 0,
                reserved: 0,
                x: [0; 30],
                q: [0; 32],
            }
        }
    }
    static mut TABLES: [Maps; 2] = [Maps::empty(), Maps::empty()];
    static mut TASKS: [Context; 2] = [Context::empty(), Context::empty()];

    pub(super) unsafe fn start() -> ! {
        unsafe {
            let table_ptr = &raw mut TABLES;
            let task_ptr = &raw mut TASKS;
            let tables = &mut *table_ptr;
            let tasks = &mut *task_ptr;
            for i in 0..2 {
                tasks[i].peer = (&raw const tasks[1 - i]) as u64;
                tasks[i].table = tables[i].init(i == 0);
                tasks[i].pc = if i == 0 {
                    reader as usize
                } else {
                    display as usize
                } as u64;
                tasks[i].sp = if i == 0 { 0x4060_0000 } else { 0x4080_0000 };
                tasks[i].status = 0x3c0;
            }
            asm!("b enter", in("x0") &tasks[0], options(noreturn));
        }
    }
}

#[unsafe(no_mangle)]
extern "C" fn boot() -> ! {
    // SAFETY: single CPU, interrupts masked, BSS cleared at entry.
    #[cfg(target_arch = "arm")]
    unsafe {
        #[cfg(all(feature = "bellatrix-usb", not(feature = "bellatrix-cable")))]
        if !usb_shelf::load() {
            scheduler::import_failed();
        }
        scheduler::start()
    }
    #[cfg(target_arch = "aarch64")]
    unsafe {
        legacy::start()
    }
}

#[cfg(target_arch = "aarch64")]
fn exchange(mut message: u64) -> u64 {
    #[cfg(target_arch = "aarch64")]
    // SAFETY: the vector saves the register file and swaps only x0, including an
    // implicit compiler memory barrier for the producer/consumer ownership transfer.
    unsafe {
        asm!("svc #0",inout("x0") message,options(nostack))
    }
    message
}

struct Reader {
    #[cfg(feature = "sim-boot-watch")]
    boot_ack: boot_ack::BootAck,
    #[cfg(feature = "reading-room")]
    supply: room::Supply,
    #[cfg(feature = "reading-room")]
    critical_seen: bool,
    /// Ticket sent to the display task for hash computation.
    pending: Option<u8>,
    // The benchmark polls busy() before calling complete().
    polls_left: Cell<u32>,
}
fn console(s: &str) {
    for byte in s.bytes() {
        // SAFETY: console syscall takes one byte, x0..x2 scratch.
        unsafe {
            #[cfg(target_arch = "arm")]
            asm!("svc #1", inout("r0") u32::from(byte) => _, out("r1") _, out("r2") _, options(nostack));
            #[cfg(target_arch = "aarch64")]
            asm!("svc #1",inout("x0") u64::from(byte)=>_,out("x1") _,out("x2") _,options(nostack))
        }
    }
}

// The display reply is the only permission to reuse the source frame and
// commit the next reading position. Do not start a new transfer or checkpoint
// if either submission or completion failed, even after a driver restart.
#[cfg(target_arch = "arm")]
#[cold]
fn display_failed() -> ! {
    console("ERROR display unconfirmed\n");
    #[cfg(feature = "sim-live-watch")]
    if boot_ack::monitor_requested() {
        // SAFETY: the reader cannot confirm the frame. Park only this QEMU
        // task without another save, transfer or progress pulse. The model's
        // independent timer remains live even if an interrupt wakes WFE.
        unsafe { asm!("2: wfe", "b 2b", options(noreturn)) }
    }
    #[cfg(feature = "sim-toprgu")]
    // SAFETY: on failed display completion stop all foreground progress.
    // An inherited timer can expire without any synthetic host reset.
    unsafe {
        asm!("2: wfe", "b 2b", options(noreturn))
    }
    #[cfg(not(feature = "sim-toprgu"))]
    // SAFETY: the reader's shutdown SVC takes no arguments and never returns.
    unsafe {
        asm!("svc #2", options(noreturn))
    }
}

impl Write for Reader {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        console(s);
        Ok(())
    }
}
impl Device for Reader {
    fn ticks(&self) -> u64 {
        inklab::counter()
    }
    fn frequency(&self) -> u64 {
        inklab::frequency()
    }
    fn accept(&mut self, ticket: u8) {
        assert!(self.pending.is_none(), "double accept");
        if ticket != PING {
            let slot = usize::from(ticket & 0x7f);
            let stride = if ticket & 0x80 != 0 {
                packed::LEN
            } else {
                inklab::SIZE
            };
            assert!(slot < inklab::BYTES / stride, "invalid frame slot");
            #[cfg(target_arch = "arm")]
            if epd::request(u32::from(ticket)) != 0 {
                display_failed();
            }
            #[cfg(target_arch = "aarch64")]
            {
                assert!(!epd::busy(), "display already busy");
                // SAFETY: the checked slot lies in pinned, identity-mapped FRAMES.
                unsafe { epd::set_fb_addr(FRAMES as u64 + (slot * stride) as u64) };
                epd::set_fb_size(stride as u32);
                epd::submit();
            }
            self.polls_left.set(epd::MAX_POLLS);
        }
        // In the interactive guest the frame pool stays immutable until
        // completion. The hash service can work while the panel scans.
        #[cfg(all(target_arch = "arm", feature = "amaro-reader"))]
        assert!(scheduler::post(ticket));
        self.pending = Some(ticket);
    }
    fn busy(&self) -> bool {
        if matches!(self.pending, None | Some(PING)) || !epd::busy() {
            return false;
        }
        let remaining = self.polls_left.get();
        assert!(remaining > 1, "inklab-epd stuck busy");
        self.polls_left.set(remaining - 1);
        core::hint::spin_loop();
        true
    }
    fn complete(&mut self) -> u64 {
        let ticket = self.pending.take().expect("complete without accept");
        if ticket != PING {
            epd::wait_done();
        }
        // The benchmark populates other frame slots during prefetch, so
        // defer its shared pool borrow until those writes are finished.
        #[cfg(target_arch = "arm")]
        {
            #[cfg(not(feature = "amaro-reader"))]
            assert!(scheduler::post(ticket));
            scheduler::collect()
        }
        #[cfg(target_arch = "aarch64")]
        exchange(u64::from(ticket))
    }
}

#[cfg(all(target_arch = "arm", feature = "amaro-reader"))]
fn check_touch(device: &mut Reader) {
    if touch::identify() != 0x5452 {
        let _ = writeln!(device, "WARN touch offline");
    } else {
        #[cfg(not(feature = "reading-room"))]
        let _ = writeln!(device, "PASS FocalTech 5452 I2C2 DMA IRQ");
    }
}

#[cfg(all(target_arch = "arm", feature = "amaro-reader"))]
fn input_event(device: &mut Reader, event: u32) -> u32 {
    if event == touch::OFFLINE {
        let _ = writeln!(device, "WARN touch offline");
        inklab::touch_report::CANCEL
    } else if event == u32::MAX {
        // A service restart loses its outstanding gesture. Do not forward
        // the failed IPC word as coordinates to the reader or KOReader.
        inklab::touch_report::CANCEL
    } else {
        event
    }
}

#[cfg(feature = "reading-room")]
fn read_pages(device: &mut Reader) {
    check_touch(device);
    room::run(device);
}

#[cfg(all(feature = "amaro-reader", not(feature = "reading-room")))]
fn read_pages(device: &mut Reader) {
    // This diagnostic returns before initializing touch or mounting books.
    // Keep it on a separate ELF profile with a service-side sector filter.
    #[cfg(feature = "ao5-inspect")]
    if cfg!(feature = "ao5-inspect") {
        let sectors = msdc::sectors();
        let _ = writeln!(device, "MSDC sectors={sectors}");
        if inklab::ao5_gpt::validate(sectors, msdc::sector) {
            let _ = writeln!(device, "PASS simulated GPT mirrors partitions=10");
        } else {
            let _ = writeln!(device, "ERROR simulated GPT");
        }
        return;
    }
    #[cfg(target_arch = "arm")]
    let mut contact = None;
    #[cfg(target_arch = "arm")]
    check_touch(device);
    #[cfg(feature = "amaro-book")]
    let book = {
        let sectors = msdc::sectors();
        let _ = writeln!(device, "MSDC sectors={sectors}");
        let Some(book) = book::Book::open(sectors) else {
            let _ = writeln!(device, "ERROR eMMC volume");
            return;
        };
        let _ = writeln!(device, "PASS eMMC FAT32 pages={}", book.pages);
        book
    };
    #[cfg(feature = "amaro-book")]
    let last = book.pages;
    #[cfg(not(feature = "amaro-book"))]
    let last = 9999;
    let mut page: u32 = 1;
    let mut mono = false;
    loop {
        #[cfg(feature = "amaro-book")]
        if book.render(page, mono).is_none() {
            let _ = writeln!(device, "ERROR eMMC page {page}");
            return;
        }
        #[cfg(not(feature = "amaro-book"))]
        // SAFETY: slot zero belongs to the reader until accept. The IPC
        // consumer only sees it while the reader is blocked in complete.
        unsafe {
            if mono {
                packed::render(&mut *FRAMES.cast(), page);
            } else {
                inklab::render(&mut *FRAMES.cast(), page);
            }
        }
        device.accept(if mono { 128 } else { 0 });
        while device.busy() {}
        let hash = device.complete();
        let bpp = if mono { 1 } else { 8 };
        let _ = writeln!(device, "PAGE {page} bpp={bpp} hash={hash:x}");
        #[cfg(feature = "kernel-check")]
        if page == 1 {
            scheduler::check_live_drivers(device);
        }
        loop {
            let key: usize;
            // SAFETY: input read (ARM32 waits for UART or EINT), caller-saved scratch registers.
            unsafe {
                #[cfg(target_arch = "arm")]
                asm!("svc #3", out("r0") key, out("r1") _, out("r2") _, options(nostack));
                #[cfg(target_arch = "aarch64")]
                asm!("svc #3", out("x0") key, out("x1") _, out("x2") _, options(nostack));
            }
            #[cfg(target_arch = "arm")]
            let key = touch::navigation(&mut contact, input_event(device, key as u32));
            #[cfg(target_arch = "aarch64")]
            let key = key as u8;
            match key {
                b'n' | b' ' => page = (page + 1).min(last),
                b'p' => page = page.saturating_sub(1).max(1),
                b'm' => mono = !mono,
                b'q' => return,
                _ => {
                    core::hint::spin_loop();
                    continue;
                }
            }
            break;
        }
    }
}

extern "C" fn reader() -> ! {
    let mut device = Reader {
        #[cfg(feature = "sim-boot-watch")]
        boot_ack: boot_ack::BootAck::default(),
        #[cfg(feature = "reading-room")]
        supply: room::Supply::Unknown,
        #[cfg(feature = "reading-room")]
        critical_seen: false,
        pending: None,
        polls_left: Cell::new(0),
    };
    let _ = writeln!(device, "PASS EL0 translation checks");
    #[cfg(target_arch = "arm")]
    let _ = writeln!(device, "PASS ARM32 SVC LPAE AO5 FDT GICv3 timer IRQ");
    #[cfg(feature = "amaro")]
    {
        assert_eq!(device.frequency(), 13_000_000);
        #[cfg(target_arch = "aarch64")]
        assert_eq!(epd::geometry(), (inklab::WIDTH, inklab::HEIGHT));
        let _ = writeln!(device, "PASS AO5 timer=13000000 panel=1272x1696");
    }
    // SAFETY: sole writer of identity mapped RAM. The reader is suspended for
    // the entire lifetime of each display borrow.
    #[cfg(feature = "kernel-check")]
    scheduler::check(&mut device);
    #[cfg(feature = "amaro-reader")]
    read_pages(&mut device);
    #[cfg(not(feature = "amaro-reader"))]
    inklab::benchmark(&mut device, unsafe { &mut *FRAMES }).expect("console");
    let _ = writeln!(device, "DONE micro");
    // SAFETY: final poweroff syscall.
    unsafe { asm!("svc #2", options(noreturn)) }
}

#[cfg(target_arch = "aarch64")]
extern "C" fn display(mut slot: u64) -> ! {
    loop {
        assert!(slot <= 255);
        // SAFETY: mapped read-only while the producer is blocked.
        let hash = consume(slot as u8, unsafe { &*FRAMES }).expect("valid ticket");
        slot = exchange(hash);
    }
}

#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    // SAFETY: invalid syscall or EL1 exception goes to the fail-stop vector.
    #[cfg(target_arch = "arm")]
    unsafe {
        asm!("udf #0", options(noreturn))
    }
    #[cfg(target_arch = "aarch64")]
    unsafe {
        asm!("brk #0", options(noreturn))
    }
}
