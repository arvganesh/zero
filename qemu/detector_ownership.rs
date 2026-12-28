//! Scripted controller for detector.rs. Compare every register, width and
//! value. Neither fake volatile access dereferences a physical address.
use std::cell::RefCell;
use std::collections::VecDeque;

mod detector;
mod touch {
    pub const DMA: usize = 0x1100_0180;
}
mod irq32 {
    pub fn barrier() {
        assert_eq!(super::next(), super::Op::Barrier);
    }
}

const BUS: usize = 0x1100_7000;
const STATUS: usize = BUS + 0x0c;
const START: usize = BUS + 0x24;
const DMA: usize = 0x1100_0088;
const HOST: [u8; 5] = [1, 0, 0x15, 0x20, 0x82];
const OFF: [u8; 5] = [2, 0, 0, 0, 0x80];

#[derive(Debug, PartialEq, Clone, Copy)]
enum Op {
    Read(usize, usize, u32),
    Write(usize, usize, u32),
    Barrier,
}
use Op::*;

thread_local! {
    static SCRIPT: RefCell<VecDeque<Op>> = const { RefCell::new(VecDeque::new()) };
}

fn next() -> Op {
    SCRIPT.with_borrow_mut(|ops| ops.pop_front().expect("unexpected controller access"))
}

unsafe fn read_volatile<T: TryFrom<u32>>(ptr: *const T) -> T {
    let Read(address, width, value) = next() else {
        panic!("unexpected read")
    };
    assert_eq!((ptr as usize, size_of::<T>()), (address, width));
    T::try_from(value).ok().expect("oversized register")
}

unsafe fn write_volatile<T: Into<u32>>(ptr: *mut T, value: T) {
    assert_eq!(next(), Write(ptr as usize, size_of::<T>(), value.into()));
}

const IDLE: [Op; 3] = [Read(DMA, 4, 0), Read(START, 2, 0), Read(STATUS, 2, 0)];

fn transfer(pointer: u32, bytes: &[u8]) -> Vec<Op> {
    let mut ops = IDLE.to_vec();
    ops.extend([
        Write(BUS + 8, 2, 0),
        Write(BUS + 0x38, 2, 1),
        Write(BUS + 0x10, 2, 0x33a),
        Write(BUS + 4, 2, 0x6a),
        Write(BUS + 0x14, 2, 1),
        Write(BUS + 0x6c, 2, bytes.len() as u32),
        Write(BUS + 0x18, 2, 2),
        Write(BUS, 1, pointer),
        Barrier,
    ]);
    ops.extend(IDLE);
    ops.extend([
        Write(START, 2, 1),
        Barrier,
        Read(STATUS, 2, 1),
        Read(START, 2, 1),
        Read(DMA, 4, 0),
    ]);
    ops.extend(bytes.iter().map(|&byte| Read(BUS, 1, byte.into())));
    ops.extend([Write(START, 2, 0), Write(STATUS, 2, 1), Barrier]);
    ops.extend(IDLE);
    ops
}

fn sample(bytes: &[u8; 5]) -> Vec<Op> {
    let mut ops = transfer(0, &[1]);
    ops.extend(transfer(7, bytes));
    ops
}

fn run(ops: Vec<Op>, failed: &mut bool, expected: u32) {
    SCRIPT.with_borrow_mut(|queue| *queue = ops.into());
    assert_eq!(detector::service(failed), expected);
    SCRIPT.with_borrow(|queue| assert!(queue.is_empty(), "unconsumed I/O {queue:?}"));
    assert_eq!(*failed, expected == u32::MAX);
}

fn rejected(ops: Vec<Op>) {
    let mut failed = false;
    run(ops, &mut failed, u32::MAX);
    run(vec![], &mut failed, u32::MAX);
}

#[test]
fn valid_detach_does_not_disable_the_next_sample() {
    assert_eq!(detector::SAMPLE, 19);
    let mut failed = false;
    for bytes in [HOST, OFF, HOST] {
        run(
            sample(&bytes),
            &mut failed,
            if bytes == HOST {
                0x53445001
            } else {
                0x53445000
            },
        );
    }
}

#[test]
fn unsupported_revisions_and_single_bit_status_changes_retire_service() {
    for revision in 0..=255 {
        if revision != 1 {
            rejected(transfer(0, &[revision]));
        }
    }
    for mut bytes in [HOST, OFF] {
        for n in 0..40 {
            bytes[n / 8] ^= 1 << (n % 8);
            rejected(sample(&bytes));
            bytes[n / 8] ^= 1 << (n % 8);
        }
    }
}

#[test]
fn busy_controller_stale_status_lost_start_or_dma_conflict_stops_immediately() {
    let ops = sample(&HOST);
    for (index, &op) in ops.iter().enumerate() {
        let Read(addr, width, value) = op else {
            continue;
        };
        if addr == BUS {
            continue;
        }
        let mut prefix = ops[..index].to_vec();
        let fault = if addr == STATUS && value == 1 {
            3
        } else {
            value ^ 1
        };
        prefix.push(Read(addr, width, fault));
        rejected(prefix);
    }
}

#[test]
fn last_valid_poll_and_timeout_on_either_transaction() {
    let ops = sample(&HOST);
    for index in 0..ops.len() {
        if ops[index] != Read(STATUS, 2, 1) {
            continue;
        }
        let mut prefix = ops[..index].to_vec();
        prefix.extend([Read(STATUS, 2, 0); 255]);
        let mut slow = prefix.clone();
        slow.extend_from_slice(&ops[index..]);
        run(slow, &mut false, 0x53445001);
        prefix.push(Read(STATUS, 2, 0));
        rejected(prefix);
    }
}
