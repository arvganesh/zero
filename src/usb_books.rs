//! One-way shelf import over the private simulated USB Ethernet link.
//! No filenames, network stack, arbitrary addresses or storage access.
use crate::journal::crc32;

const TO_GUEST: &[u8; 18] = b"\x02ZERO\x01\x02ZERO\x02\x88\xb5ZB01";
const TO_HOST: &[u8; 18] = b"\x02ZERO\x02\x02ZERO\x01\x88\xb5ZB01";
const CHUNK: usize = 1024;
const HEADER: usize = 4096;
const RECORD: usize = 8192;
const MAGIC: &[u8; 8] = b"ZERORAM1";

pub struct Import<'a> {
    slot: &'a mut [u8],
    attempt: u8,
    position: usize,
    total: usize,
    checksum: u32,
}

impl<'a> Import<'a> {
    pub fn new(slot: &'a mut [u8]) -> Option<Self> {
        Self::for_attempt(slot, 0)
    }

    /// The on-demand transfer runs later on the same link. Distinguish its
    /// frames from delayed packets from any of the three startup attempts.
    pub fn for_append(slot: &'a mut [u8], attempt: u8) -> Option<Self> {
        let mut import = Self::for_attempt(slot, attempt)?;
        import.attempt |= 0x80;
        Some(import)
    }

    /// Start the original transfer or one of two retries. The loader owns
    /// cleanup on failure, including a lost DONE after publication. It must
    /// wipe the slot before retrying so a shorter shelf has no stale tail.
    pub fn for_attempt(slot: &'a mut [u8], attempt: u8) -> Option<Self> {
        if attempt > 2 {
            return None;
        }
        slot.get_mut(..8)?.fill(0);
        Some(Self {
            slot,
            attempt,
            position: 0,
            total: 0,
            checksum: 0,
        })
    }

    /// Inspect the contiguous records after the last frame and whole-shelf
    /// checksum succeed. The loader can validate the reader index before DONE.
    pub fn completed_payload(&self) -> Option<&[u8]> {
        if self.total <= HEADER || self.position != self.total {
            return None;
        }
        self.slot.get(HEADER..self.total)
    }

    /// READY (0), ACK (2), DONE (3). Never echo any published book bytes.
    pub fn reply(&self) -> [u8; 60] {
        let mut packet = [0; 60];
        packet[..18].copy_from_slice(TO_HOST);
        packet[18] = if self.position == 0 {
            0
        } else if self.position == self.total {
            3
        } else {
            2
        };
        packet[19] = self.attempt;
        packet[20..24].copy_from_slice(&(self.position as u32).to_le_bytes());
        packet[24..28].copy_from_slice(&(self.total as u32).to_le_bytes());
        packet[28..32].copy_from_slice(&self.checksum.to_le_bytes());
        packet
    }

    /// Accept only consecutive whole chunks. The caller discards the entire
    /// session on any error. Publish the magic only after the last check.
    pub fn accept(&mut self, frame: &[u8]) -> Option<bool> {
        self.accept_checked(frame, |_| true)
    }

    /// Run the caller's full record check before publication and DONE.
    pub fn accept_checked(
        &mut self,
        frame: &[u8],
        validate: impl FnOnce(&[u8]) -> bool,
    ) -> Option<bool> {
        if frame.len() != 32 + CHUNK
            || &frame[..18] != TO_GUEST
            || frame[18..20] != [1, self.attempt]
        {
            return None;
        }
        let word = |at| u32::from_le_bytes(frame[at..at + 4].try_into().unwrap());
        let total = word(24) as usize;
        let checksum = word(28);
        let start = self.position;
        let end = start.checked_add(CHUNK)?;
        if word(20) as usize != start
            || end > total
            || total > self.slot.len()
            || total <= HEADER
            || !(total - HEADER).is_multiple_of(RECORD)
        {
            return None;
        }
        let data = &frame[32..];
        if start == 0 {
            if &data[..8] != MAGIC
                || word(40) as usize != (total - HEADER) / RECORD
                || word(44) as usize != total - HEADER
                || word(48) != checksum
            {
                return None;
            }
        } else if total != self.total || checksum != self.checksum {
            return None;
        }
        if start < HEADER
            && data[20usize.saturating_sub(start)..]
                .iter()
                .any(|&b| b != 0)
        {
            return None;
        }
        if end > HEADER && (end - HEADER).is_multiple_of(RECORD) && data[CHUNK - 1] != 0x0c {
            return None;
        }
        if start == 0 {
            self.total = total;
            self.checksum = checksum;
        }
        let skip = 8usize.saturating_sub(start);
        self.slot[start + skip..end].copy_from_slice(&data[skip..]);
        if end == total {
            if crc32(&self.slot[HEADER..total]) != checksum || !validate(&self.slot[HEADER..total])
            {
                return None;
            }
            self.slot[..8].copy_from_slice(MAGIC);
        }
        self.position = end;
        Some(end == total)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const LEN: usize = HEADER + RECORD;
    fn fixture() -> [u8; LEN] {
        shelf()
    }
    fn shelf<const N: usize>() -> [u8; N] {
        let mut data = [0; N];
        data[..8].copy_from_slice(MAGIC);
        data[8..12].copy_from_slice(&(((N - HEADER) / RECORD) as u32).to_le_bytes());
        data[12..16].copy_from_slice(&((N - HEADER) as u32).to_le_bytes());
        for (i, record) in data[HEADER..].chunks_exact_mut(RECORD).enumerate() {
            record.fill(i as u8 + 1);
            record[RECORD - 1] = 12;
        }
        let sum = crc32(&data[HEADER..]);
        data[16..20].copy_from_slice(&sum.to_le_bytes());
        data
    }
    fn chunk(data: &[u8], offset: usize) -> [u8; CHUNK + 32] {
        let mut f = [0; CHUNK + 32];
        f[..18].copy_from_slice(TO_GUEST);
        f[18] = 1;
        f[20..24].copy_from_slice(&(offset as u32).to_le_bytes());
        f[24..28].copy_from_slice(&(data.len() as u32).to_le_bytes());
        f[28..32].copy_from_slice(&data[16..20]);
        f[32..].copy_from_slice(&data[offset..offset + CHUNK]);
        f
    }
    #[test]
    fn accept_publishes_payload_rejected_by_shelf_parser() {
        // Holdout3 finding usb-shelf-rs: Import::accept passes a vacuous
        // validator (|_| true), so a CRC-valid but structurally invalid shelf
        // reaches publication/DONE even though shelf_check::valid rejects it.
        let data = fixture(); // synthetic framing fixture, not a valid INKSHLF2 shelf
        let mut dst = [0u8; LEN];
        let mut rx = Import::new(&mut dst).unwrap();
        for offset in (0..LEN).step_by(CHUNK) {
            assert!(rx.accept(&chunk(&data, offset)).is_some());
        }
        let payload = rx.completed_payload().unwrap();
        assert!(!crate::shelf_check::valid(payload),
                "fixture must be structurally invalid for shelf_check");
        assert_eq!(&dst[..8], MAGIC, "Import::accept still published it");
    }

    #[test]
    fn publish_only_after_complete_payload() {
        let data = fixture();
        let mut dst = [0xaa; LEN + 8];
        let mut rx = Import::new(&mut dst).unwrap();
        assert_eq!(rx.reply()[18], 0);
        for offset in (0..LEN).step_by(CHUNK) {
            assert_eq!(&rx.slot[..8], &[0; 8]);
            assert!(rx.completed_payload().is_none());
            let done = offset + CHUNK == LEN;
            assert_eq!(rx.accept(&chunk(&data, offset)), Some(done));
            assert_eq!(rx.reply()[18], if done { 3 } else { 2 });
        }
        assert_eq!(rx.completed_payload(), Some(&data[HEADER..]));
        assert_eq!(rx.accept(&chunk(&data, 0)), None);
        assert_eq!(&dst[..LEN], &data);
        assert_eq!(&dst[LEN..], &[0xaa; 8]);
    }
    #[test]
    fn reject_wrong_frames_and_interrupted_or_mixed_streams() {
        let data = fixture();
        let first = chunk(&data, 0);
        let mut dst = [0; LEN];
        for i in 0..52 {
            let mut bad = first;
            bad[i] ^= 1;
            assert_eq!(Import::new(&mut dst).unwrap().accept(&bad), None);
        }
        let mut rx = Import::new(&mut dst).unwrap();
        assert_eq!(rx.accept(&first[..100]), None);
        assert_eq!(rx.accept(&chunk(&data, CHUNK)), None);
        assert_eq!(rx.accept(&first), Some(false));
        assert_eq!(rx.accept(&first), None);
        for i in [24, 28, 32] {
            let mut bad = chunk(&data, CHUNK);
            bad[i] ^= 1;
            assert_eq!(rx.accept(&bad), None);
        }
        assert_eq!(&dst[..8], &[0; 8]);
    }
    #[test]
    fn bad_payload_cannot_mount() {
        for at in [HEADER, LEN - 1] {
            let mut data = fixture();
            data[at] ^= 1;
            let mut dst = fixture();
            let mut rx = Import::new(&mut dst).unwrap();
            for offset in (0..LEN).step_by(CHUNK) {
                let expected = (offset + CHUNK < LEN).then_some(false);
                assert_eq!(rx.accept(&chunk(&data, offset)), expected);
            }
            assert!(rx.completed_payload().is_none());
            assert_eq!(&dst[..8], &[0; 8]);
        }
    }

    #[test]
    fn invalid_attempt_does_not_invalidate_a_published_shelf() {
        let mut dst = fixture();
        for attempt in 3..=u8::MAX {
            assert!(Import::for_attempt(&mut dst, attempt).is_none());
        }
        assert_eq!(dst, fixture());
        assert!(Import::for_attempt(&mut [1; 7], 1).is_none());
    }

    #[test]
    fn every_frame_is_bound_to_its_attempt_before_writing() {
        let data = fixture();
        for attempt in 0..=2 {
            let mut dst = [0xa5; LEN];
            let mut rx = Import::for_attempt(&mut dst, attempt).unwrap();
            assert_eq!(rx.reply()[18..20], [0, attempt]);
            assert_eq!(rx.reply()[20..], [0; 40]);
            for offset in (0..LEN).step_by(CHUNK) {
                let mut frame = chunk(&data, offset);
                let previous = rx.reply();
                let mut before = [0; CHUNK];
                before.copy_from_slice(&rx.slot[offset..offset + CHUNK]);
                for wrong in [0, 1, 2, 3, u8::MAX] {
                    if wrong == attempt {
                        continue;
                    }
                    frame[19] = wrong;
                    assert_eq!(rx.accept(&frame), None);
                    assert!(rx.completed_payload().is_none());
                    assert_eq!(rx.reply(), previous);
                    assert_eq!(rx.slot[offset..offset + CHUNK], before);
                    assert_eq!(rx.slot[..8], [0; 8]);
                }
                frame[19] = attempt;
                let done = offset + CHUNK == LEN;
                assert_eq!(rx.accept(&frame), Some(done));
                let reply = rx.reply();
                assert_eq!(reply[18..20], [if done { 3 } else { 2 }, attempt]);
                assert_eq!(reply[20..24], ((offset + CHUNK) as u32).to_le_bytes());
                assert_eq!(reply[24..32], frame[24..32]);
                assert_eq!(reply[32..], [0; 28]);
            }
            assert_eq!(dst, data);
        }
    }

    #[test]
    fn interrupted_longer_shelf_then_shorter_retry() {
        const LONG: usize = LEN + RECORD;
        let long = shelf::<LONG>();
        let short = fixture();
        let mut slot = [0; LONG];
        // Attempt 0 is interrupted deep in record two. Attempt 1 loses
        // its final transport acknowledgement after local publication.
        for (attempt, stop) in [(0, LONG - CHUNK), (1, LONG)] {
            let mut rx = Import::for_attempt(&mut slot, attempt).unwrap();
            for offset in (0..stop).step_by(CHUNK) {
                let mut frame = chunk(&long, offset);
                frame[19] = attempt;
                assert_eq!(rx.accept(&frame), Some(offset + CHUNK == LONG));
            }
            assert_eq!(&slot[..8] == MAGIC, stop == LONG);
            assert!(slot[LEN..].iter().any(|&b| b != 0));
            // The loader discards even a completed shelf when sending
            // DONE failed. A fresh attempt must advertise zero progress.
            slot.fill(0);
        }
        let mut rx = Import::for_attempt(&mut slot, 2).unwrap();
        assert_eq!(rx.reply()[19], 2);
        assert_eq!(rx.reply()[20..], [0; 40]);
        for offset in (0..LEN).step_by(CHUNK) {
            let mut frame = chunk(&short, offset);
            frame[19] = 2;
            assert_eq!(rx.accept(&frame), Some(offset + CHUNK == LEN));
        }
        assert_eq!(rx.reply()[18..20], [3, 2]);
        assert_eq!(rx.completed_payload(), Some(&short[HEADER..]));
        assert_eq!(&slot[..LEN], &short);
        assert!(slot[LEN..].iter().all(|&b| b == 0));
    }

    #[test]
    fn append_never_accepts_pending_startup_data() {
        let shelf = fixture();
        for id in 0..=2 {
            let mut slot = [0u8; LEN];
            let mut rx = Import::for_append(&mut slot, id).unwrap();
            assert_eq!(rx.reply()[19], 0x80 | id);
            let mut data = chunk(&shelf, 0);
            for stale in 0..=2 {
                data[19] = stale;
                assert!(rx.accept(&data).is_none());
            }
            data[19] = 0x80 | id;
            assert_eq!(rx.accept(&data), Some(false));
        }
    }
    #[test]
    fn validation_failure_never_publishes_or_replies_done() {
        let shelf = fixture();
        let mut slot = [0u8; LEN];
        let mut rx = Import::new(&mut slot).unwrap();
        for n in (0..LEN).step_by(CHUNK) {
            let expected = (n + CHUNK < LEN).then_some(false);
            assert_eq!(rx.accept_checked(&chunk(&shelf, n), |_| false), expected);
        }
        assert_ne!(rx.reply()[18], 3);
        assert!(rx.completed_payload().is_none());
        assert_eq!(&slot[..8], &[0; 8]);
    }
}
