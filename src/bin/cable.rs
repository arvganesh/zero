//! Simulator connector status. Host writes a single read-only-for-EL0
//! sample, independent of PMIC input, USB link status and user intent.
use inklab::connector::{Mode, classify, permit};

pub(super) const PAGE: usize = 0x4201_1000;

pub(super) fn read() -> u32 {
    // SAFETY: reader and USB both map this aligned simulator word read-only.
    unsafe { (PAGE as *const u32).read_volatile() }
}

// Bracket actual read-only virtual PMIC telemetry with connector samples.
// This runs in the reader, which can ask the input service for telemetry.
pub(super) fn request(before: u32) -> Result<u32, Mode> {
    let external = super::pmic::sample().and_then(|s| {
        inklab::pmic_status::sample(
            s.bat_stat,
            s.dcin_stat,
            s.chg_state,
            s.vbat_raw,
            s.temp_stat,
            s.temp_raw,
        )
        .map(|(status, _)| status.external)
    });
    // A descriptor may veto data even when the virtual detector supplies
    // VBUS. Its only supported positive state is an actual SDP, never CDP.
    let detected = permit(before, before, external)
        && super::detector::standard_port().ok_or(Mode::DetectorFault)?;
    let after = read();
    if detected && inklab::connector::standard_port(before) && permit(before, after, external) {
        Ok(after)
    } else if before != after || classify(after, external) == Mode::Ready {
        Err(Mode::Blocked)
    } else {
        Err(classify(after, external))
    }
}
