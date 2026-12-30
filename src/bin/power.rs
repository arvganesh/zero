//! User policy for Reading Room standby. Slot 0 stays intact across sleep.
use super::{BLACK, GRAY, HEAD, Ink, LABEL, PAPER, Reader};
use crate::{
    FRAMES,
    touch::{IDLE, IDLE_TICKS},
};
use core::arch::asm;
use core::fmt::Write;
use inklab::Device;

// Synthetic supply events only. Neither a cable nor an unknown reading
// implies charging. The simulator never drives a real charge controller.
#[derive(Clone, Copy, PartialEq)]
pub(crate) enum Supply {
    Unknown,
    Battery,
    Charging,
    Full,
    Paused,
}

impl Supply {
    fn event(event: u32) -> Option<Self> {
        Some(match u8::try_from(event).ok()? {
            b'[' => Self::Battery,
            b']' => Self::Charging,
            b'=' => Self::Full,
            b'!' => Self::Paused,
            b'~' => Self::Unknown,
            _ => return None,
        })
    }

    fn label(self) -> &'static str {
        match self {
            Self::Unknown => "Unknown",
            Self::Battery => "On battery",
            Self::Charging => "Charging",
            Self::Full => "Fully charged",
            Self::Paused => "Charging paused",
        }
    }
}

fn status(device: &mut Reader, supply: Supply) {
    let _ = writeln!(device, "POWER simulated {}", supply.label());
}

use inklab::touch_report::CANCEL;
// Logical cover edges from the simulator terminal, independent of GPIO levels.
const CLOSE: u32 = b'{' as u32;
const OPEN: u32 = b'}' as u32;
// Reserved by the virtual cable bridge, outside the viewer's keyboard range.
// The byte carries no power state. Only the PMIC can supply that reading.
#[cfg(feature = "bellatrix-cable")]
const CONNECTOR_CHANGED: u32 = 0x80;
// Simulator notification only. The byte carries no power or sensor data.
#[cfg(feature = "sim-live-power")]
const POWER_CHANGED: u32 = 0x81;
#[cfg(feature = "sim-live-power")]
const RECHECK: u64 = 15 * crate::irq32::SECOND as u64;

fn present(device: &mut Reader, slot: u8) {
    device.accept(slot);
    device.complete();
}

// UART controls supported by the reader, including Return and Escape.
// Keep high bytes reserved for model notifications across every profile.
// Touch reports and the idle sentinel are wider than one byte.
fn background_byte(event: u32) -> bool {
    event <= 255 && !matches!(event, 13 | 27 | 32..=126)
}

// Supply reports and a redundant cover-open edge are background events.
// Neither counts as interaction in the native view or KOReader.
fn awake_event(device: &mut Reader, event: u32) -> u32 {
    let event = crate::input_event(device, event);
    // The awake reader checks current power on demand at import time.
    // Never turn a connector notification into a gesture or reset idle time.
    if background_byte(event) || event == OPEN {
        return 0;
    }
    if let Some(supply) = Supply::event(event) {
        device.supply = supply;
        status(device, supply);
        return 0;
    }
    event
}

fn remaining(device: &Reader, start: u64) -> u32 {
    u64::from(IDLE_TICKS).saturating_sub(device.ticks().wrapping_sub(start)) as u32
}

fn timed_wait(ticks: u32) -> u32 {
    let raw: u32;
    // SAFETY: SVC 8 takes a positive timeout and returns an event or IDLE.
    unsafe { asm!("svc #8", inout("r0") ticks => raw, out("r1") _, out("r2") _, options(nostack)) };
    raw
}

// Only the simulated runtime monitor needs periodic proof of progress.
// Stay in the reader task so an IRQ alone can never keep a stuck reader alive.
#[cfg(any(feature = "sim-live-watch", feature = "sim-toprgu"))]
fn watched_wait(device: &mut Reader, ticks: u32) -> u32 {
    #[cfg(feature = "sim-live-watch")]
    device.boot_ack.pulse();
    #[cfg(feature = "sim-toprgu")]
    let _ = device;
    timed_wait(ticks.min(crate::irq32::SECOND))
}

pub(super) fn input(device: &mut Reader) -> u32 {
    let start = device.ticks();
    let event = loop {
        let ticks = remaining(device, start);
        if ticks == 0 {
            break IDLE;
        }
        #[cfg(not(any(feature = "sim-live-watch", feature = "sim-toprgu")))]
        let raw = timed_wait(ticks);
        #[cfg(any(feature = "sim-live-watch", feature = "sim-toprgu"))]
        let raw = watched_wait(device, ticks);
        // Recheck the original inactivity deadline after each short wait.
        #[cfg(any(feature = "sim-live-watch", feature = "sim-toprgu"))]
        if raw == IDLE {
            continue;
        }
        let event = awake_event(device, raw);
        if event != 0 {
            break event;
        }
    };
    filter(device, event, |_| {})
}

// KOReader can enter standby from its timed input loop too. While asleep,
// use the ordinary indefinite input wait, never the 20 ms mailbox poll.
#[cfg(feature = "ko-service")]
pub(super) fn ko_input(
    device: &mut Reader,
    last_input: &mut u64,
    before_sleep: impl FnOnce(&mut Reader),
) -> u32 {
    let mut event: u32;
    // SAFETY: SVC 7 returns 0 on a mailbox timer tick.
    unsafe { asm!("svc #7", out("r0") event, out("r1") _, out("r2") _, options(nostack)) };
    event = awake_event(device, event);
    if event == 0 {
        if remaining(device, *last_input) != 0 {
            return 0;
        }
        event = IDLE;
    }
    let result = filter(device, event, before_sleep);
    *last_input = device.ticks();
    result
}

const LOW: &str = "low-battery";
const CHARGING: u32 = 1 << 8;
const DISCHARGING: u32 = 1 << 9;

// Only a deliberate key or a new touch may consume a critical warning.
// Motion, releases, mailbox polling and gauge refreshes never take a page away.
fn filter(device: &mut Reader, event: u32, before_sleep: impl FnOnce(&mut Reader)) -> u32 {
    let key = (1..=255).contains(&event) && event != u32::from(b'q');
    let press = event >> 31 != 0 && (event >> 24) & 3 == 0;
    let reason = if event == CLOSE {
        "cover"
    } else if (key || press) && critical(device) {
        LOW
    } else if event == IDLE {
        "idle"
    } else if event == u32::from(b'z') {
        "key"
    } else {
        return event;
    };
    before_sleep(device);
    standby(device, reason);
    CANCEL
}

// The simulator publishes one aligned word at the low end of the
// reader's private bank. Missing/invalid samples never look like 0%.
fn reading() -> Option<(i32, u32)> {
    // SAFETY: mapped in the reader task, separate from the descending stack.
    let raw = unsafe { core::ptr::read_volatile((inklab::RAM_BASE + 0x040_0000) as *const u32) };
    let percent = (raw & 255) as i32;
    let flags = raw & (CHARGING | DISCHARGING);
    (raw & !0x3ff == 0x5a42_0000 && percent <= 100 && flags != CHARGING | DISCHARGING)
        .then_some((percent, flags))
}

// Redraws and wake can observe recovery, but only deliberate awake input
// may trigger a warning. Unknown readings never reset the hysteresis.
fn observe(device: &mut Reader, sample: Option<(i32, u32)>) -> bool {
    let Some((percent, flags)) = sample else {
        return false;
    };
    if flags == CHARGING || percent >= 8 {
        device.critical_seen = false;
    }
    flags == DISCHARGING && percent <= 5
}

fn critical(device: &mut Reader) -> bool {
    if observe(device, reading()) && !device.critical_seen {
        device.critical_seen = true;
        return true;
    }
    false
}

pub(super) fn gauge(ink: &mut Ink, x: i32, y: i32) {
    draw_gauge(ink, x, y, reading());
}

#[inline(always)]
fn bolt(ink: &mut Ink, x: i32, y: i32) {
    for (r, color) in [(4, PAPER), (2, BLACK)] {
        ink.line(x + 29, y - 15, x + 17, y, r, color);
        ink.line(x + 17, y, x + 30, y, r, color);
        ink.line(x + 30, y, x + 19, y + 15, r, color);
    }
}

fn draw_gauge(ink: &mut Ink, x: i32, y: i32, sample: Option<(i32, u32)>) {
    let mut text = super::Label { buf: [0; 96], n: 0 };
    if let Some((percent, _)) = sample {
        let _ = write!(text, "{percent}%");
    } else {
        let _ = text.write_str("—");
    }
    ink.rect(x, y - 13, 48, 26, BLACK);
    ink.rect(x + 3, y - 10, 42, 20, PAPER);
    ink.rect(x + 49, y - 6, 4, 12, BLACK);
    if let Some((percent, flags)) = sample {
        ink.rect(x + 5, y - 8, (38 * percent + 50) / 100, 16, BLACK);
        if flags == CHARGING {
            bolt(ink, x, y);
        }
    }
    ink.text(x + 64, y + 10, super::SMALL, text.text(), BLACK);
}

#[cfg(feature = "bellatrix-power")]
type Telemetry = Option<(inklab::pmic_status::Status, Option<u16>)>;

#[cfg(feature = "bellatrix-power")]
fn sample_power() -> Telemetry {
    crate::pmic::sample().and_then(|s| {
        inklab::pmic_status::sample(
            s.bat_stat,
            s.dcin_stat,
            s.chg_state,
            s.vbat_raw,
            s.temp_stat,
            s.temp_raw,
        )
    })
}

#[cfg(feature = "bellatrix-power")]
fn telemetry(device: &mut Reader, ink: &mut Ink, sample: &Telemetry) {
    ink.center(636, 1220, super::SMALL, "Virtual battery", GRAY);
    let Some((status, temp)) = sample else {
        let _ = writeln!(device, "PMIC unavailable");
        ink.center(636, 1296, LABEL, "Reading unavailable", BLACK);
        return;
    };
    // The live trial gets charger status from the same validated sample as
    // the text. A sensor fault or a cable alone never earns a charge icon.
    #[cfg(feature = "sim-live-power")]
    if status.mode == "Charging" {
        bolt(ink, 1050, 86);
    }
    let mut text = super::Label { buf: [0; 96], n: 0 };
    if let Some(mv) = status.voltage_mv {
        let _ = write!(text, "{mv} mV   •   ");
    }
    if let Some(value) = temp {
        let _ = write!(text, "{}.{} °C   •   ", value / 10, value % 10);
    } else {
        let _ = text.write_str("Temp unavailable   •   ");
    }
    let _ = text.write_str(status.mode);
    ink.center(636, 1282, LABEL, text.text(), BLACK);
    let supply = if status.external {
        "Power connected"
    } else {
        "Power disconnected"
    };
    ink.center(636, 1340, LABEL, supply, GRAY);
    let _ = write!(device, "PMIC external={} mv=", status.external);
    if let Some(mv) = status.voltage_mv {
        let _ = write!(device, "{mv}");
    } else {
        let _ = device.write_str("unknown");
    }
    let _ = device.write_str(" temp_deci_c=");
    if let Some(value) = temp {
        let _ = write!(device, "{value}");
    } else {
        let _ = device.write_str("unknown");
    }
    let _ = writeln!(device, " mode={}", status.mode);
}

#[cfg(feature = "sim-live-power")]
struct Monitor {
    sample: Telemetry,
    checked: u64,
}

#[cfg(feature = "sim-live-power")]
impl Monitor {
    fn read(device: &Reader) -> Self {
        Self {
            sample: sample_power(),
            checked: device.ticks(),
        }
    }

    // Use the reader's existing watchdog wakeups to catch missed changes.
    fn refresh(&mut self, device: &mut Reader, low: bool, closed: bool, notified: bool) {
        if !notified && device.ticks().wrapping_sub(self.checked) < RECHECK {
            return;
        }
        let next = Self::read(device);
        let changed = self.sample != next.sample;
        *self = next;
        if changed {
            cover(device, low, closed, self);
            let reason = if notified { "event" } else { "timer" };
            let _ = writeln!(device, "POWER refreshed {reason}");
        } else if notified {
            let _ = writeln!(device, "POWER unchanged");
        }
    }
}

fn cover(
    device: &mut Reader,
    low: bool,
    closed: bool,
    #[cfg(feature = "sim-live-power")] monitor: &Monitor,
) {
    {
        // SAFETY: no outstanding display submission. The reader owns slot 1
        // and holds no other reference to this range during drawing.
        let page = unsafe { &mut *FRAMES.cast::<inklab::Page>().add(1) };
        let mut ink = Ink::new(page);
        ink.clear(false);
        // Keep the warning and the icon consistent even if the host
        // publishes a new reading while the cover is being drawn.
        let sample = reading();
        let low = observe(device, sample) && low && device.critical_seen;
        #[cfg(feature = "sim-live-power")]
        let sample = sample.map(|(percent, _)| (percent, 0));
        draw_gauge(&mut ink, 1050, 86, sample);
        ink.book(636, 744, 74, BLACK);
        let hint = if closed && cfg!(feature = "sim-lid") {
            "Open the cover to resume"
        } else if closed {
            "Press } to open the cover"
        } else if low {
            "Tap to keep reading"
        } else {
            "Tap to wake"
        };
        if low {
            ink.center(636, 913, HEAD, "Mac battery low", BLACK);
            ink.center(636, 991, LABEL, "Connect your Mac to power.", GRAY);
            ink.center(636, 1060, LABEL, hint, BLACK);
        } else {
            let title = if closed { "Cover closed" } else { "Zero" };
            ink.center(636, 913, HEAD, title, BLACK);
            ink.center(636, 991, LABEL, hint, GRAY);
        }
        #[cfg(all(feature = "bellatrix-power", not(feature = "sim-live-power")))]
        telemetry(device, &mut ink, &sample_power());
        #[cfg(feature = "sim-live-power")]
        telemetry(device, &mut ink, &monitor.sample);
        if device.supply != Supply::Unknown {
            ink.pill(386, 1460, 500, 96, 238);
            ink.center(636, 1521, LABEL, device.supply.label(), BLACK);
            ink.center(636, 1614, super::SMALL, "Simulated power", GRAY);
        }
    }
    present(device, 1);
}

pub(super) fn standby(device: &mut Reader, reason: &str) {
    #[cfg(feature = "ko-service")]
    super::ko::word(49).store(1, core::sync::atomic::Ordering::Release);
    // Only standby can have a closed cover. Keep its latch here so a
    // second close never creates a nested sleep or a second checkpoint.
    let mut closed = reason == "cover";
    let previous_light = super::light::suspend();
    // Sample before drawing so a change during the PMIC read still triggers
    // another read. A queued event for the same attachment needs no redraw.
    #[cfg(feature = "bellatrix-cable")]
    let mut attachment = crate::cable::read();
    #[cfg(feature = "sim-live-power")]
    let mut monitor = Monitor::read(device);
    cover(
        device,
        reason == LOW,
        closed,
        #[cfg(feature = "sim-live-power")]
        &monitor,
    );
    let _ = writeln!(device, "POWER standby {reason}");
    loop {
        #[cfg(not(any(feature = "sim-live-watch", feature = "sim-toprgu")))]
        let wake = crate::input_event(device, super::input());
        #[cfg(any(feature = "sim-live-watch", feature = "sim-toprgu"))]
        let wake = {
            let raw = watched_wait(device, crate::irq32::SECOND);
            #[cfg(feature = "sim-live-power")]
            {
                let notified = raw == POWER_CHANGED;
                // A stream of redundant edges, motion or release reports
                // can prevent every short wait from timing out. Check the
                // elapsed deadline here even when the wait returned input.
                monitor.refresh(device, reason == LOW, closed, notified);
                if notified {
                    continue;
                }
            }
            if raw == IDLE {
                continue;
            }
            crate::input_event(device, raw)
        };
        #[cfg(feature = "bellatrix-cable")]
        if wake == CONNECTOR_CHANGED {
            let current = crate::cable::read();
            if current != attachment {
                attachment = current;
                cover(device, reason == LOW, closed);
                let _ = writeln!(device, "POWER connector refreshed");
            }
            continue;
        }
        if background_byte(wake) {
            continue;
        }
        if let Some(supply) = Supply::event(wake) {
            if supply != device.supply {
                device.supply = supply;
                cover(
                    device,
                    reason == LOW,
                    closed,
                    #[cfg(feature = "sim-live-power")]
                    &monitor,
                );
            }
            status(device, supply);
            continue;
        }
        if wake == CLOSE {
            if !closed {
                closed = true;
                cover(
                    device,
                    reason == LOW,
                    true,
                    #[cfg(feature = "sim-live-power")]
                    &monitor,
                );
                let _ = writeln!(device, "POWER cover closed");
            }
            continue;
        }
        if wake == OPEN {
            if closed {
                break;
            }
            continue;
        }
        if closed {
            continue;
        }
        // Ignore motion and the tail of a gesture that started before sleep.
        if wake >> 31 == 0 || (wake >> 24) & 3 == 0 {
            break;
        }
    }
    observe(device, reading());
    // The virtual light latches during the scan. Keep the companion paused
    // until the restored frame is confirmed, including on a failed wake.
    super::light::resume(previous_light);
    present(device, 0);
    // The visible page is restored. Discard touches queued while it was
    // hidden before the book, return dialog or companion can receive them.
    let result: u32;
    // SAFETY: SVC 20 takes no parameters and returns the input service status.
    unsafe { asm!("svc #20", out("r0") result, out("r1") _, out("r2") _, options(nostack)) };
    crate::input_event(device, result);
    #[cfg(feature = "ko-service")]
    super::ko::word(49).store(0, core::sync::atomic::Ordering::Release);
    let _ = writeln!(device, "POWER resumed");
}
