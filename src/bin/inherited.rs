//! Inherited timer in the isolated Bellatrix4 model. Only the supervisor
//! in the reader ASID can touch this page. No register setup or shutdown.
pub(crate) const TAG: u32 = u32::from_le_bytes(*b"ZRG1");
pub(crate) const BASE: usize = 0x1000_7000;
const SLOT: usize = 0x4600_0200;
const HZ: u64 = 13_000_000;
const PERIOD: u64 = 31 * HZ;
const INTERVAL: u64 = 15 * HZ;
const MODE: u32 = 0x2200_006d;
const LENGTH: u32 = 0xf808;
const PERMIT: [u32; 8] = [
    TAG,
    !TAG,
    BASE as u32,
    !(BASE as u32),
    31,
    !31,
    HZ as u32,
    !(HZ as u32),
];

#[cfg(not(test))]
core::arch::global_asm!(
    r#".pushsection .rodata.zero_rgu,"aR",%progbits
    .word {slot}, {slot_inv}, {base}, {base_inv}
    .popsection"#,
    slot = const SLOT as u32,
    slot_inv = const !(SLOT as u32),
    base = const BASE as u32,
    base_inv = const !(BASE as u32),
);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Service {
    AwaitHome,
    Serving(u64),
    Refused,
}

impl Service {
    // No periodic interrupt is a proof of reader health. The only events
    // are a confirmed Home frame and subsequent foreground timed waits.
    fn due(&mut self, home: bool, now: u64) -> bool {
        match *self {
            Self::AwaitHome => home,
            Self::Serving(previous) => match now.checked_sub(previous) {
                Some(elapsed) if elapsed < PERIOD => elapsed >= INTERVAL,
                _ => {
                    *self = Self::Refused;
                    false
                }
            },
            Self::Refused => false,
        }
    }

    fn progress(
        &mut self,
        home: bool,
        now: u64,
        grant: impl FnOnce() -> [u32; 8],
        registers: impl FnOnce() -> (u32, u32),
    ) -> bool {
        if !self.due(home, now) {
            return false;
        }
        // The host supplies this opt-in marker in immutable simulator RAM.
        // It is a build/launch convention, not hardware authentication.
        if grant() != PERMIT || registers() != (MODE, LENGTH) {
            *self = Self::Refused;
            return false;
        }
        *self = Self::Serving(now);
        true
    }

    #[cfg(not(test))]
    pub(crate) fn event(&mut self, home: bool) {
        let now = inklab::counter();
        let regs = BASE as *mut u32;
        let permit = || {
            // SAFETY: aligned, reserved high launcher gap before the ELF,
            // read-only in all four task translation tables.
            core::array::from_fn(|i| unsafe { (SLOT as *const u32).add(i).read_volatile() })
        };
        // SAFETY: only called from the masked reader SVC with this model's
        // privileged device mapping and an exact opt-in grant.
        if self.progress(home, now, permit, || unsafe {
            (regs.read_volatile(), regs.add(1).read_volatile())
        }) {
            // SAFETY: only the simulated reload register. No mutable timeout,
            // interrupt, mode or reset configuration is exposed to the task.
            unsafe {
                regs.add(2).write_volatile(0x1971);
                core::arch::asm!("dsb sy", options(nostack, preserves_flags));
            }
        }
    }
}

#[cfg(not(test))]
pub(crate) fn home() {
    // SAFETY: register-only, reader-only notification with no payload.
    unsafe {
        core::arch::asm!("svc #21", inout("r0") TAG => _, inout("r1") !TAG => _,
                         out("r2") _, options(nostack));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn step(s: &mut Service, home: bool, now: u64) -> bool {
        s.progress(home, now, || PERMIT, || (MODE, LENGTH))
    }

    #[test]
    fn immutable_grant_precedes_any_register_access() {
        assert_eq!(SLOT, 0x46000200);
        for bit in 0..256 {
            let mut s = Service::AwaitHome;
            let mut grant = PERMIT;
            grant[bit / 32] ^= 1 << (bit % 32);
            assert!(!s.progress(true, 1, || grant, || panic!("read before grant")));
            assert_eq!(s, Service::Refused);
            assert!(!step(&mut s, true, 2));
        }
    }

    #[test]
    fn input_before_home_and_input_storm_do_not_feed() {
        let mut s = Service::AwaitHome;
        assert!(!s.progress(false, HZ, || panic!(), || panic!()));
        assert!(step(&mut s, true, 2 * HZ));
        for n in 0..15000 {
            assert!(!s.progress(n % 2 == 0, 2 * HZ + n * HZ / 1000, || panic!(), || panic!()));
        }
        assert!(step(&mut s, false, 17 * HZ));
        assert!(step(&mut s, false, 32 * HZ));
    }

    #[test]
    fn changed_ownership_or_clock_refuses_permanently() {
        for bit in 0..64 {
            let mut s = Service::Serving(10);
            let changed = (u64::from(LENGTH) << 32 | u64::from(MODE)) ^ (1 << bit);
            assert!(!s.progress(
                false,
                10 + INTERVAL,
                || PERMIT,
                || (changed as u32, (changed >> 32) as u32)
            ));
            assert_eq!(s, Service::Refused);
        }
        for now in [9, 10 + PERIOD, u64::MAX] {
            let mut s = Service::Serving(10);
            assert!(!s.progress(false, now, || panic!(), || panic!()));
            assert_eq!(s, Service::Refused);
        }
    }
}
