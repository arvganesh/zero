//! One-time boot acknowledgment in private reader RAM, Bellatrix simulation only.
//! The optional live watch also observes progress through the reader's input loop.

const REQUEST: u32 = 0x5152_455a;
const READY: u32 = 0x5944_525a;

// Preserve a description of both protocol tags in the audited ELF even
// when the compiler emits their comparisons as immediate instructions.
#[cfg(not(test))]
core::arch::global_asm!(
    r#".pushsection .rodata.zero_watch,"aR",%progbits
    .word {request}, {request_inv}, {ready}, {ready_inv}
    .popsection"#,
    request = const REQUEST,
    request_inv = const !REQUEST,
    ready = const READY,
    ready_inv = const !READY,
);

#[cfg(all(feature = "sim-live-watch", not(test)))]
const PULSE: usize = inklab::RAM_BASE + 0x040_0220;
#[cfg(all(feature = "sim-live-watch", not(test)))]
const _: () = assert!(PULSE == 0x4640_0220);

// Keep the pulse location visible to the offline build profile audit.
#[cfg(all(feature = "sim-live-watch", not(test)))]
core::arch::global_asm!(
    r#".pushsection .rodata.zero_live,"aR",%progbits
    .word {pulse}, {pulse_inv}
    .popsection"#,
    pulse = const PULSE as u32,
    pulse_inv = const !(PULSE as u32),
);

// Only the Bellatrix runtime watchdog profile owns this protocol. A
// shutdown after a display fault would terminate the VM and its watchdog.
// Allow the startup deadline or the live deadline to run to completion.
#[cfg(any(feature = "sim-live-watch", test))]
fn monitored(words: [u32; 8]) -> bool {
    let nonce = words[2];
    !matches!(nonce, 0 | u32::MAX)
        && words[..4] == [REQUEST, !REQUEST, nonce, !nonce]
        && (words[4..] == [0; 4] || words[4..] == [nonce, !nonce, !READY, READY])
}

#[cfg(all(feature = "sim-live-watch", not(test)))]
pub(crate) fn monitor_requested() -> bool {
    let base = (PULSE - 32) as *const u32;
    // SAFETY: this is the same private aligned mailbox used by home().
    // The reader is the only guest writer and is terminating this session.
    monitored(core::array::from_fn(|i| unsafe {
        base.add(i).read_volatile()
    }))
}

#[derive(Default)]
pub(crate) struct BootAck {
    attempted: bool,
    #[cfg(any(feature = "sim-live-watch", test))]
    nonce: u32,
    #[cfg(any(feature = "sim-live-watch", test))]
    counter: u32,
}

impl BootAck {
    #[cfg(not(test))]
    pub(crate) fn home(&mut self) {
        const ADDRESS: usize = inklab::RAM_BASE + 0x040_0200;
        const _: () = assert!(ADDRESS == 0x4640_0200);
        // SAFETY: the relocated reader owns this aligned 32-byte range at
        // the bottom of its private bank. The emulator initializes it before
        // CPU launch and only observes it thereafter.
        unsafe { self.respond(ADDRESS as *mut u32) }
    }

    // SAFETY: base points to eight aligned, initialized little-endian
    // words. The reader is the sole writer of the final four words.
    unsafe fn respond(&mut self, base: *mut u32) {
        if core::mem::replace(&mut self.attempted, true) {
            return;
        }
        // SAFETY: every index lies inside the eight-word mailbox.
        let [tag, inverse, nonce, check, a, b, c, d] =
            core::array::from_fn(|i| unsafe { base.add(i).read_volatile() });
        if tag != REQUEST
            || inverse != !REQUEST
            || matches!(nonce, 0 | u32::MAX)
            || check != !nonce
            || (a | b | c | d) != 0
        {
            return;
        }
        // SAFETY: only the response half is writable. Publish the commit
        // tag last so an interrupted operation cannot signal readiness.
        unsafe {
            base.add(4).write_volatile(nonce);
            base.add(5).write_volatile(!nonce);
            base.add(6).write_volatile(!READY);
            #[cfg(target_arch = "arm")]
            core::arch::asm!("dsb sy", options(nostack, preserves_flags));
            base.add(7).write_volatile(READY);
            #[cfg(target_arch = "arm")]
            core::arch::asm!("dsb sy", options(nostack, preserves_flags));
        }
        #[cfg(any(feature = "sim-live-watch", test))]
        {
            // Accept the attempt number only once, after posting READY.
            self.nonce = nonce;
        }
    }

    #[cfg(all(feature = "sim-live-watch", not(test)))]
    pub(crate) fn pulse(&mut self) {
        // SAFETY: the emulator reserves these four words immediately after
        // the boot mailbox. The unprivileged reader is the sole writer.
        unsafe { self.publish(PULSE as *mut u32) }
    }

    // SAFETY: slot points to four aligned, writable little-endian words.
    #[cfg(any(feature = "sim-live-watch", test))]
    unsafe fn publish(&mut self, slot: *mut u32) {
        if self.nonce == 0 {
            return;
        }
        self.counter = self.counter.wrapping_add(1).max(1);
        // SAFETY: publish the count last. During updates the old count and
        // the new inverse disagree, so a partial update cannot count as progress.
        unsafe {
            slot.add(1).write_volatile(!self.counter);
            slot.add(2).write_volatile(self.nonce);
            slot.add(3).write_volatile(!self.nonce);
            #[cfg(target_arch = "arm")]
            core::arch::asm!("dsb sy", options(nostack, preserves_flags));
            slot.write_volatile(self.counter);
            #[cfg(target_arch = "arm")]
            core::arch::asm!("dsb sy", options(nostack, preserves_flags));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(nonce: u32) -> [u32; 8] {
        [REQUEST, !REQUEST, nonce, !nonce, 0, 0, 0, 0]
    }

    fn home(ack: &mut BootAck, words: &mut [u32; 8]) {
        // SAFETY: one isolated mailbox, exclusively borrowed for this call.
        unsafe { ack.respond(words.as_mut_ptr()) };
    }

    fn pulse(ack: &mut BootAck, words: &mut [u32; 4]) {
        // SAFETY: only this call can write the four-word test slot.
        unsafe { ack.publish(words.as_mut_ptr()) };
    }

    #[test]
    fn fault_wait_requires_a_complete_startup_or_runtime_request() {
        assert!(!monitored([0; 8]));
        assert!(!monitored(request(0)));
        assert!(!monitored(request(u32::MAX)));
        let mut running = request(47);
        home(&mut BootAck::default(), &mut running);
        for words in [request(47), running] {
            assert!(monitored(words));
            for bit in 0..256 {
                let mut damaged = words;
                damaged[bit / 32] ^= 1 << (bit % 32);
                assert!(!monitored(damaged));
            }
        }
        running[4..6].copy_from_slice(&[22, !22]);
        assert!(!monitored(running));
    }

    #[test]
    fn pulses_keep_the_original_nonce_and_skip_zero_on_wrap() {
        let nonce = 0xabc1_2345;
        let mut ack = BootAck::default();
        let mut slot = [0; 4];
        pulse(&mut ack, &mut slot);
        assert_eq!(slot, [0; 4]);
        home(&mut ack, &mut request(nonce));
        pulse(&mut ack, &mut slot);
        assert_eq!(slot, [1, !1, nonce, !nonce]);
        home(&mut ack, &mut request(37));
        pulse(&mut ack, &mut slot);
        assert_eq!(slot, [2, !2, nonce, !nonce]);
        ack.counter = u32::MAX - 1;
        pulse(&mut ack, &mut slot);
        assert_eq!(slot, [u32::MAX, 0, nonce, !nonce]);
        pulse(&mut ack, &mut slot);
        assert_eq!(slot, [1, !1, nonce, !nonce]);
    }

    #[test]
    fn invalid_or_late_requests_never_enable_pulses() {
        for bit in 0..256 {
            let mut ack = BootAck::default();
            let mut slot = [0; 4];
            let mut words = request(15);
            words[bit / 32] ^= 1 << (bit % 32);
            home(&mut ack, &mut words);
            pulse(&mut ack, &mut slot);
            assert_eq!(slot, [0; 4]);
            home(&mut ack, &mut request(83));
            pulse(&mut ack, &mut slot);
            assert_eq!(slot, [0; 4]);
        }
    }

    #[test]
    fn publishes_only_the_response_once() {
        for nonce in [1, 0x89ab_cdef, u32::MAX - 1] {
            let mut words = request(nonce);
            let mut ack = BootAck::default();
            home(&mut ack, &mut words);
            assert_eq!(words[..4], request(nonce)[..4]);
            assert_eq!(words[4..], [nonce, !nonce, 0xa6bb_ada5, 0x5944_525a]);
            words = request(17);
            home(&mut ack, &mut words);
            assert_eq!(words, request(17));
        }
    }

    #[test]
    fn rejects_bad_nonce_and_late_request() {
        for mut words in [request(0), request(u32::MAX), [0; 8], [u32::MAX; 8]] {
            let mut ack = BootAck::default();
            let old = words;
            home(&mut ack, &mut words);
            assert_eq!(words, old);
            words = request(17);
            home(&mut ack, &mut words);
            assert_eq!(words, request(17));
        }
    }

    #[test]
    fn rejects_every_single_bit_error_and_nonempty_responses() {
        for i in 0..256 {
            let mut words = request(0xabcdef12);
            words[i / 32] ^= 1 << (i % 32);
            let old = words;
            home(&mut BootAck::default(), &mut words);
            assert_eq!(words, old);
        }
        for count in 1..=4 {
            let mut words = request(31);
            words[4..4 + count].copy_from_slice(&[31, !31, !READY, READY][..count]);
            let old = words;
            home(&mut BootAck::default(), &mut words);
            assert_eq!(words, old);
        }
    }
}
