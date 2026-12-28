//! Host fixture for test_pmic_ownership.py. No pointer is ever dereferenced.
use std::cell::RefCell;

extern crate self as inklab;
pub const RAM_BASE: usize = if cfg!(feature = "sim-live-power") {
    0x4600_0000
} else {
    0x4000_0000
};

mod pmic;
mod touch {
    pub const DMA: usize = 0x1100_0180;
    pub const I2C: usize = 0x1001_e000;
}
mod irq32 {
    pub fn barrier() {
        super::model(|m| m.pending = false);
    }
}

const TX: usize = if cfg!(feature = "sim-live-power") {
    0x47a0_2000
} else {
    0x41a0_2000
};
const RX: usize = TX + 0x40;
const OWNER: usize = TX + 0x80;
const BUS: usize = 0x1001_9000;
const DMA: usize = 0x1100_0100;
const STATUS: usize = BUS + 0x0c;
const START: usize = BUS + 0x24;
const ENABLE: usize = DMA + 8;

#[derive(Default, Clone, Copy, PartialEq, Debug)]
enum Fault {
    #[default]
    None,
    BusyOnSubmit,
    LostEnable,
    Timeout,
    Nack,
    LostStart,
    LostDma,
    StaleOnClear,
    MissingData,
    ShortRead,
    Overrun,
}

#[derive(Default)]
struct Model {
    fault: Fault,
    delayed_fault: Option<(u32, Fault)>,
    temp_stat: u8,
    regs: std::collections::BTreeMap<usize, u32>,
    owner: u32,
    pending: bool,
    accesses: usize,
    buffers: usize,
    reads: usize,
    polls: usize,
    transfers: Vec<u32>,
}

thread_local! { static MODEL: RefCell<Model> = RefCell::default(); }
fn model<R>(f: impl FnOnce(&mut Model) -> R) -> R {
    MODEL.with_borrow_mut(f)
}

impl Model {
    fn get(&self, address: usize) -> u32 {
        self.regs.get(&address).copied().unwrap_or(0)
    }
    fn idle(&self) -> bool {
        [ENABLE, START, STATUS].iter().all(|&a| self.get(a) == 0)
    }
    fn read(&mut self, address: usize) -> u32 {
        if address == OWNER {
            return self.owner;
        }
        self.accesses += 1;
        match address {
            RX => {
                assert!(self.idle() && !self.pending, "premature DMA consumption");
                self.reads += 1;
            }
            STATUS if self.get(START) == 1 => {
                self.polls += 1;
                assert!(self.polls <= 256, "unbounded completion poll");
            }
            STATUS | ENABLE | START => {}
            _ => panic!("unexpected volatile read"),
        }
        self.get(address)
    }
    fn write(&mut self, address: usize, value: u32) {
        if address == OWNER {
            assert!(value == 0 || self.idle());
            self.owner = value;
            self.pending = true;
            return;
        }
        self.accesses += 1;
        assert_eq!(self.owner, 0, "transfer must disarm first");
        match (address, value) {
            (TX | RX, _) => {
                assert!(self.idle() && !self.pending, "unsafe DMA buffer reuse");
                self.buffers += 1;
            }
            (ENABLE, 1) => assert!(self.idle() && !self.pending),
            (START, 1) => {
                assert!(!self.pending);
                assert_eq!(self.get(ENABLE), 1);
                self.transfer();
                if self.fault == Fault::LostStart {
                    return;
                }
            }
            (STATUS, 1) => {
                assert_eq!(self.get(STATUS), 1);
                if self.fault != Fault::StaleOnClear {
                    self.regs.insert(STATUS, 0);
                }
                self.pending = true;
                return;
            }
            (ENABLE | START, 0) => assert_eq!(self.get(STATUS), 1),
            _ => assert!(
                (BUS..BUS + 0x80).contains(&address) || (DMA..DMA + 0x80).contains(&address)
            ),
        }
        if address != TX && address != RX {
            self.pending = true;
        }
        if address == DMA + 0x28 && self.fault == Fault::BusyOnSubmit {
            self.regs.insert(ENABLE, 1);
        }
        if address != ENABLE || self.fault != Fault::LostEnable {
            self.regs.insert(address, value);
        }
    }
    fn transfer(&mut self) {
        let pointer = self.get(TX);
        self.transfers.push(pointer);
        self.polls = 0;
        if let Some((target, fault)) = self.delayed_fault
            && pointer == target
        {
            self.fault = fault;
        }
        let length = if matches!(pointer, 0x8c | 0xa1) { 2 } else { 1 };
        // One fixed pointer byte followed by a repeated START read.
        for (address, expected) in [
            (BUS + 4, 0x4b << 1),
            (BUS + 0x10, 0x33e),
            (BUS + 0x14, 1),
            (BUS + 0x18, 2),
            (BUS + 0x6c, length),
            (DMA + 0x1c, TX as u32),
            (DMA + 0x20, RX as u32),
            (DMA + 0x24, 1),
            (DMA + 0x28, length),
            (DMA + 0x54, 0),
            (DMA + 0x58, 0),
            (RX, 0xffff),
        ] {
            assert_eq!(self.regs.get(&address), Some(&expected));
        }
        let reply = match pointer {
            0x67 => 0xff30,
            0x68 => 0xff01,
            0x65 => 0xff00,
            0x6c => 0xff00 | u32::from(self.temp_stat),
            0x8c => 0xa00f,
            0xa1 => 0xf00a,
            _ => panic!("unexpected register"),
        };
        let status = match self.fault {
            Fault::Timeout => 0,
            Fault::Nack => 3,
            _ => 1,
        };
        self.regs.insert(STATUS, status);
        if self.fault == Fault::LostDma {
            self.regs.insert(ENABLE, 0);
        }
        let bytes = match self.fault {
            Fault::MissingData => return,
            Fault::ShortRead => (self.get(RX) & 0xff00) | (reply & 0xff),
            Fault::Overrun => 0x0030,
            _ => reply,
        };
        self.regs.insert(RX, bytes);
    }
}

// Use typed values for the register width and the two-byte RX slot.
trait Word {
    fn pack(self) -> u32;
    fn unpack(word: u32) -> Self;
}
macro_rules! integer {
    ($kind:ty) => {
        impl Word for $kind {
            fn pack(self) -> u32 {
                self.into()
            }
            fn unpack(word: u32) -> Self {
                word.try_into().unwrap()
            }
        }
    };
}
integer!(u8);
integer!(u16);
integer!(u32);
impl Word for [u8; 2] {
    fn pack(self) -> u32 {
        u16::from_le_bytes(self).into()
    }
    fn unpack(word: u32) -> Self {
        u16::try_from(word).unwrap().to_le_bytes()
    }
}
unsafe fn read_volatile<T: Word>(ptr: *const T) -> T {
    T::unpack(model(|m| m.read(ptr as usize)))
}
unsafe fn write_volatile<T: Word>(ptr: *mut T, value: T) {
    model(|m| m.write(ptr as usize, value.pack()));
}

fn stays_disarmed() {
    // Even if the controller later appears idle, neither operation may
    // touch any register or DMA byte until a new VM is initialized.
    let accesses = model(|m| {
        assert_eq!(m.owner, 0);
        m.regs.clear();
        m.fault = Fault::None;
        m.accesses
    });
    for op in [pmic::STATUS, pmic::VOLTAGE] {
        assert_eq!(pmic::service(op), None);
    }
    model(|m| assert_eq!(m.accesses, accesses));
}

#[test]
fn success_rearms_and_preserves_register_order() {
    pmic::initialize();
    // A nonzero status also exercises packing the high byte.
    for (temp_stat, reply) in [(0, 0x130), (0x42, 0x4200_0130)] {
        model(|m| m.temp_stat = temp_stat);
        assert_eq!(pmic::service(pmic::STATUS), Some(reply));
        assert_eq!(pmic::service(pmic::VOLTAGE), Some(0x0af0_0fa0));
    }
    model(|m| {
        assert_eq!(m.transfers, [0x67, 0x68, 0x65, 0x6c, 0x8c, 0xa1].repeat(2));
        assert_eq!(m.reads, 12);
        assert!(m.idle() && m.owner != 0 && !m.pending);
    });
}

#[test]
fn stale_setup_or_late_busy_never_touches_buffers() {
    for address in [START, STATUS, ENABLE] {
        for before_init in [true, false] {
            model(|m| *m = Model::default());
            if !before_init {
                pmic::initialize();
            }
            model(|m| {
                m.regs.insert(address, 1);
            });
            if before_init {
                pmic::initialize();
                // Clear the external condition so only the startup latch
                // can prevent a later request.
                model(|m| m.regs.clear());
            }
            assert_eq!(pmic::service(pmic::STATUS), None);
            model(|m| assert_eq!(m.buffers, 0));
            stays_disarmed();
        }
    }
}

#[test]
fn partial_second_sample_cannot_reuse_prior_data() {
    pmic::initialize();
    assert_eq!(pmic::service(pmic::VOLTAGE), Some(0x0af0_0fa0));
    model(|m| m.delayed_fault = Some((0xa1, Fault::ShortRead)));
    assert_eq!(pmic::service(pmic::VOLTAGE), None);
    model(|m| assert_eq!(m.transfers, [0x8c, 0xa1, 0x8c, 0xa1]));
    stays_disarmed();
}

#[test]
fn failure_inside_a_sample_discards_partial_results() {
    let sequence = [0x67, 0x68, 0x65, 0x6c, 0x8c, 0xa1];
    for (index, &pointer) in sequence.iter().enumerate().skip(1) {
        let malformed = if index < 4 {
            Fault::Overrun
        } else {
            Fault::ShortRead
        };
        for fault in [Fault::Timeout, Fault::Nack, Fault::MissingData, malformed] {
            model(|m| {
                *m = Model {
                    delayed_fault: Some((pointer, fault)),
                    ..Model::default()
                }
            });
            pmic::initialize();
            let status = pmic::service(pmic::STATUS);
            if index < 4 {
                assert_eq!(status, None);
            } else {
                assert_eq!(status, Some(0x130));
                assert_eq!(pmic::service(pmic::VOLTAGE), None);
            }
            model(|m| {
                assert_eq!(m.transfers, sequence[..=index]);
                let rx_consumed = !matches!(fault, Fault::Timeout | Fault::Nack);
                assert_eq!(m.reads, index + usize::from(rx_consumed));
            });
            stays_disarmed();
        }
    }
}

#[test]
fn ambiguous_submission_or_completion_never_consumes_rx() {
    for fault in [
        Fault::BusyOnSubmit,
        Fault::LostEnable,
        Fault::Timeout,
        Fault::Nack,
        Fault::LostStart,
        Fault::LostDma,
        Fault::StaleOnClear,
    ] {
        model(|m| {
            *m = Model {
                fault,
                ..Model::default()
            }
        });
        pmic::initialize();
        assert_eq!(pmic::service(pmic::STATUS), None, "{fault:?}");
        model(|m| {
            assert_eq!(m.reads, 0);
            let submitted = !matches!(fault, Fault::BusyOnSubmit | Fault::LostEnable);
            assert_eq!(m.transfers.len(), usize::from(submitted));
            if fault == Fault::Timeout {
                assert_eq!(m.polls, 256);
            }
        });
        stays_disarmed();
    }
}

#[test]
fn missing_short_or_oversized_reply_stops_polling() {
    for (fault, op) in [
        (Fault::MissingData, pmic::STATUS),
        (Fault::ShortRead, pmic::VOLTAGE),
        (Fault::Overrun, pmic::STATUS),
    ] {
        model(|m| {
            *m = Model {
                fault,
                ..Model::default()
            }
        });
        pmic::initialize();
        assert_eq!(pmic::service(op), None);
        model(|m| assert_eq!(m.reads, 1));
        stays_disarmed();
    }
}
