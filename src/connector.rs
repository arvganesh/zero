//! USB data policy for the simulated connector. The caller must also
//! require an explicit import request while the reader is awake.

/// What the reader can offer for one connector sample.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Mode {
    /// The connector reports no cable.
    Offline,
    /// A dry power-only port supplies external power.
    PowerOnly,
    /// Unsafe, unknown or incomplete readings prevent data transfer.
    Blocked,
    /// An invalid detector response has disabled USB for this session.
    DetectorFault,
    /// A dry downstream port has power and can offer an import.
    Ready,
}

/// The connector descriptor can identify the data pins independently of VBUS.
/// Use permit() as well before starting an import.
pub fn data_port(word: u32) -> bool {
    word >> 16 == 0x5a43 && word & 0xff00 != 0 && matches!(word as u8, 2 | 3)
}

/// The virtual MAX20342 can confirm only a standard downstream port.
/// Require that exact descriptor in both the reader and USB task.
pub fn standard_port(word: u32) -> bool {
    data_port(word) && word as u8 == 2
}

/// Decode the simulator's 0x5a43 tag, nonzero attachment generation and
/// exact port code. External power comes from a separate PMIC reading.
/// Neither source establishes how much current reaches the battery.
pub fn classify(word: u32, external: Option<bool>) -> Mode {
    if word >> 16 != 0x5a43 || word & 0xff00 == 0 {
        return Mode::Blocked;
    }
    match (word as u8, external) {
        (0, _) => Mode::Offline,
        (1, Some(true)) => Mode::PowerOnly,
        (_, Some(true)) if data_port(word) => Mode::Ready, // dry SDP or CDP
        _ => Mode::Blocked, // wet (4), unknown (5), reserved or unpowered
    }
}

/// Check both sides of a power reading for the same eligible attachment.
/// The simulator must change generation on reconnect and avoid reusing a
/// generation while an earlier request is outstanding.
pub fn permit(before: u32, after: u32, external: Option<bool>) -> bool {
    before == after && classify(after, external) == Mode::Ready
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn virtual_detector_can_only_match_a_valid_sdp() {
        for code in 0..=255 {
            assert_eq!(standard_port(0x5a430100 | code), code == 2);
        }
        assert!(!standard_port(0x5a430002));
        assert!(!standard_port(0x5a440102));
    }

    #[test]
    fn dry_power_only_and_detached_never_offer_import() {
        for external in [None, Some(false), Some(true)] {
            assert_eq!(classify(0x5a43_0100, external), Mode::Offline);
            assert!(!permit(0x5a43_0100, 0x5a43_0100, external));
            assert!(!permit(0x5a43_0101, 0x5a43_0101, external));
        }
        assert_eq!(classify(0x5a43_0101, Some(true)), Mode::PowerOnly);
    }

    #[test]
    fn every_attached_port_needs_confirmed_power() {
        for code in 1..=255 {
            let word = 0x5a43_b700 | code;
            for external in [None, Some(false)] {
                assert_eq!(classify(word, external), Mode::Blocked);
                assert!(!permit(word, word, external));
            }
        }
    }

    #[test]
    fn only_exact_dry_data_codes_work_at_each_valid_generation() {
        for generation in 1..=255 {
            for code in 0..=255 {
                let word = 0x5a43_0000 | (generation << 8) | code;
                let expected = match code {
                    0 => Mode::Offline,
                    1 => Mode::PowerOnly,
                    2 | 3 => Mode::Ready,
                    _ => Mode::Blocked,
                };
                assert_eq!(classify(word, Some(true)), expected);
                assert_eq!(permit(word, word, Some(true)), expected == Mode::Ready);
            }
        }
    }

    #[test]
    fn invalid_tag_or_zero_generation_blocks_even_a_stable_data_port() {
        for code in [2, 3] {
            let zero = 0x5a43_0000 | code;
            assert_eq!(classify(zero, Some(true)), Mode::Blocked);
            assert!(!permit(zero, zero, Some(true)));
            for bit in 16..32 {
                let word = (0x5a43_0100 | code) ^ (1 << bit);
                assert_eq!(classify(word, Some(true)), Mode::Blocked);
                assert!(!permit(word, word, Some(true)));
            }
        }
    }

    #[test]
    fn disconnect_replacement_and_reclassification_revoke_request() {
        let before = 0x5a43_ff02;
        for after in [
            0x5a43_ff00,
            0x5a43_ff01,
            0x5a43_ff03,
            0x5a43_ff04,
            0x5a43_ff05,
            0x5a43_0102,
            0,
            u32::MAX,
        ] {
            assert!(!permit(before, after, Some(true)));
            assert!(!permit(after, before, Some(true)));
        }
    }
}
