//! Single-use trial selection. The caller supplies the backing store and
//! implements ordered invalidation with readback before we consider a jump.
pub const MAGIC: u32 = u32::from_le_bytes(*b"TRY1");
pub type Ticket = [u32; 4];

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
#[repr(u32)]
pub enum Decision {
    NoRequest = 1,
    Torn = 2,
    NotCleared = 3,
    WrongImage = 4,
    Try = 5,
}

pub fn decide(
    ticket: Ticket,
    consume: impl FnOnce() -> Ticket,
    checksum: impl FnOnce() -> u32,
) -> Decision {
    if ticket == [0; 4] {
        return Decision::NoRequest;
    }
    // A failed invalidation must never grant permission to start a trial.
    if consume() != [0; 4] {
        return Decision::NotCleared;
    }
    let [tag, checksum_word, inverse, footer] = ticket;
    if tag != MAGIC || footer != !MAGIC || checksum_word != !inverse {
        return Decision::Torn;
    }
    if checksum_word != checksum() {
        return Decision::WrongImage;
    }
    Decision::Try
}

#[cfg(test)]
mod tests {
    use super::*;
    const CRC: u32 = 0x8486ef11;
    const VALID: Ticket = [MAGIC, CRC, !CRC, !MAGIC];

    #[test]
    fn consume_before_reading_trial_and_do_not_retry() {
        let words = core::cell::Cell::new(VALID);
        for expected in [Decision::Try, Decision::NoRequest] {
            let actual = decide(
                words.get(),
                || {
                    assert_eq!(expected, Decision::Try);
                    words.set([0; 4]);
                    words.get()
                },
                || {
                    assert_eq!(words.get(), [0; 4]);
                    assert_eq!(expected, Decision::Try);
                    CRC
                },
            );
            assert_eq!(actual, expected);
        }
    }

    #[test]
    fn bit_errors_and_partial_invalidation() {
        for bit in 0..128 {
            let mut bad = VALID;
            bad[bit / 32] ^= 1 << (bit % 32);
            assert_eq!(decide(bad, || [0; 4], || panic!()), Decision::Torn);
        }
        for mask in 1..16 {
            let partial = core::array::from_fn(|i| if mask & (1 << i) != 0 { VALID[i] } else { 0 });
            assert_eq!(decide(VALID, || partial, || panic!()), Decision::NotCleared);
            if mask < 15 {
                assert_eq!(decide(partial, || [0; 4], || panic!()), Decision::Torn);
            }
        }
        assert_eq!(decide(VALID, || [0; 4], || !CRC), Decision::WrongImage);
    }
}
