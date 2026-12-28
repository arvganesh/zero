//! Simulator front light. Two words in private reader RAM, outside the
//! gauge and journal acknowledgement. No I²C, GPIO or power-controller IO.
use super::*;

const OUTPUT: *mut u32 = (inklab::RAM_BASE + 0x040_0100) as *mut u32;
const SETTINGS: *mut u32 = (inklab::RAM_BASE + 0x040_0104) as *mut u32;
const OFF: u32 = 0x5a4c0000;
const PRESETS: [(u32, u32); 3] = [(0, 0), (24, 0), (8, 12)];

#[derive(Clone, Copy, PartialEq)]
struct Light {
    brightness: u32,
    warmth: u32,
}

fn settings() -> Option<u32> {
    // SAFETY: aligned word, private reader page below the descending stack.
    let word = unsafe { SETTINGS.read_volatile() };
    (word >> 20 == 0x5a4 && (0..4).all(|i| ((word >> (i * 5)) & 31) <= 24)).then_some(word)
}

pub(super) fn enabled() -> bool {
    settings().is_some()
}

fn current(dark: bool) -> Option<Light> {
    let pair = settings()? >> if dark { 10 } else { 0 };
    Some(Light {
        brightness: pair & 31,
        warmth: (pair >> 5) & 31,
    })
}

fn output(value: u32) {
    // SAFETY: the reader owns this aligned word. Only the opt-in QEMU
    // display model observes it, on a completed panel refresh.
    unsafe { OUTPUT.write_volatile(value) }
}

pub(super) fn apply(dark: bool) {
    if let Some(light) = current(dark) {
        output(OFF | light.brightness | light.warmth << 8);
    }
}

pub(super) fn suspend() -> Option<u32> {
    settings()?;
    // SAFETY: same reader-owned output word as in output().
    let previous = unsafe { OUTPUT.read_volatile() };
    output(OFF);
    Some(previous)
}

pub(super) fn resume(saved: Option<u32>) {
    if let Some(word) = saved {
        output(word);
    }
}

pub(super) fn sun(ink: &mut Ink, x: i32, y: i32) {
    ink.dot(x, y, 15, BLACK);
    ink.dot(x, y, 10, PAPER);
    for (dx, dy) in [
        (1, 0),
        (0, 1),
        (-1, 0),
        (0, -1),
        (1, 1),
        (-1, 1),
        (-1, -1),
        (1, -1),
    ] {
        let (a, b) = if dx * dy == 0 { (21, 29) } else { (15, 20) };
        ink.line(x + a * dx, y + a * dy, x + b * dx, y + b * dy, 2, BLACK);
    }
}

pub(super) fn row(ink: &mut Ink, dark: bool) {
    if let Some(light) = current(dark) {
        sun(ink, 112, 1198);
        ink.text(171, 1212, BOLD, "Front light", BLACK);
        let summary = label!(
            "Brightness {}   •   Warmth {}",
            light.brightness,
            light.warmth
        );
        ink.text(
            1092 - width(LABEL, summary.text()),
            1210,
            LABEL,
            summary.text(),
            GRAY,
        );
        ink.arrow(1160, 1198, 1, BLACK);
    }
}

fn slider(ink: &mut Ink, y: i32, title: &str, level: u32, left: &str, right: &str) {
    ink.text(88, y - 100, TEXT, title, BLACK);
    let n = label!("{level} / 24");
    ink.text(1184 - width(BOLD, n.text()), y - 100, BOLD, n.text(), BLACK);
    for x in [141, 1131] {
        ink.dot(x, y, 52, 232);
        ink.rect(x - 18, y - 3, 36, 6, BLACK);
    }
    ink.rect(1128, y - 18, 6, 36, BLACK);
    let handle = 252 + level as i32 * 32;
    ink.rect(252, y - 4, 768, 8, RULE);
    ink.rect(252, y - 4, handle - 252, 8, BLACK);
    for i in 0..=6 {
        let x = 252 + i * 128;
        ink.dot(x, y, 8, if x < handle { BLACK } else { 156 });
    }
    ink.dot(handle, y, 26, BLACK);
    ink.dot(handle, y, 16, PAPER);
    ink.text(250, y + 78, SMALL, left, GRAY);
    ink.text(1022 - width(SMALL, right), y + 78, SMALL, right, GRAY);
}

fn draw(ink: &mut Ink, light: Light, dark: bool) {
    ink.0.fill(PAPER);
    ink.arrow(90, 68, -1, BLACK);
    ink.text(145, 80, BOLD, "Back", BLACK);
    power::gauge(ink, 1050, 68);
    ink.rect(0, 137, 1272, 2, BLACK);
    sun(ink, 119, 247);
    ink.text(184, 266, HEAD, "Front light", BLACK);
    let mode = if dark { "Dark mode" } else { "Light mode" };
    ink.text(1184 - width(BOLD, mode), 259, BOLD, mode, GRAY);
    slider(ink, 550, "Brightness", light.brightness, "Off", "Bright");
    slider(ink, 865, "Warmth", light.warmth, "Cool", "Warm");
    ink.rect(88, 1020, 1096, 2, RULE);
    ink.text(88, 1103, SMALL, "PRESETS", GRAY);
    for (i, name) in ["Off", "Daylight", "Bedtime"].iter().enumerate() {
        let x = 88 + i as i32 * 374;
        let active = if i == 0 {
            light.brightness == 0
        } else {
            (light.brightness, light.warmth) == PRESETS[i]
        };
        ink.pill(x, 1150, 348, 110, if active { BLACK } else { 232 });
        ink.center(
            x + 174,
            1218,
            BOLD,
            name,
            if active { PAPER } else { BLACK },
        );
    }
    ink.center(
        636,
        1360,
        LABEL,
        "Light and dark mode keep separate settings.",
        GRAY,
    );
    ink.pill(88, 1480, 1096, 116, BLACK);
    ink.center(636, 1552, BOLD, "Done", PAPER);
    if dark {
        for px in ink.0.iter_mut() {
            *px = 255 - *px;
        }
    }
}

// The handle moves on release. Use a separate target for each step
// button so a drag off one cannot accidentally jump to the other end.
fn control(x: u32, y: u32) -> u8 {
    match (x, y) {
        (0..=320, 0..=138) | (88..=1184, 1480..=1596) => 1,
        (60..=1212, 476..=624) => {
            if x < 215 {
                2
            } else if x > 1057 {
                3
            } else {
                4
            }
        }
        (60..=1212, 791..=939) => {
            if x < 215 {
                5
            } else if x > 1057 {
                6
            } else {
                7
            }
        }
        (88..=1184, 1140..=1270) if (x - 88) % 374 < 348 => 8 + ((x - 88) / 374) as u8,
        _ => 0,
    }
}

pub(super) fn open(device: &mut Reader, dark: bool) -> bool {
    let Some(mut light) = current(dark) else {
        return false;
    };
    let mut down = None;
    let mut displayed = None;
    let mut report = true;
    loop {
        if displayed != Some(light) {
            // SAFETY: the caller completed the previous panel transfer.
            let mut ink = Ink(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
            draw(&mut ink, light, dark);
            output(OFF | light.brightness | light.warmth << 8);
            device.accept(0);
            device.complete();
            if let Some(word) = settings() {
                let shift = if dark { 10 } else { 0 };
                let pair = light.brightness | light.warmth << 5;
                // SAFETY: persist only the pair confirmed on the panel.
                unsafe { SETTINGS.write_volatile((word & !(1023 << shift)) | pair << shift) };
            }
            displayed = Some(light);
        }
        if report {
            let _ = writeln!(
                device,
                "LIGHT brightness={} warmth={} dark={}",
                light.brightness, light.warmth, dark
            );
            report = false;
        }
        let e = power::input(device);
        let x = e & 4095;
        let y = (e >> 12) & 4095;
        let action = if e >> 31 == 0 {
            match e as u8 {
                b'q' => return true,
                b'L' | b'\r' | 27 => 1,
                b'-' => 2,
                b'+' => 3,
                b',' => 5,
                b'.' => 6,
                b'0' => 8,
                b'1' => 9,
                b'2' => 10,
                _ => continue,
            }
        } else {
            match (e >> 24) & 3 {
                0 => {
                    down = Some((x, y));
                    continue;
                }
                1 => {
                    let Some((a, b)) = down.take() else { continue };
                    let c = control(x, y);
                    if control(a, b) != c
                        || b.abs_diff(y) > 100
                        || (c != 4 && c != 7 && a.abs_diff(x) > 64)
                    {
                        continue;
                    }
                    c
                }
                2 => continue,
                _ => {
                    down = None;
                    continue;
                }
            }
        };
        let value = ((x.saturating_sub(252) + 16) / 32).min(24);
        match action {
            1 => return false,
            2 => light.brightness = light.brightness.saturating_sub(1),
            3 => light.brightness = (light.brightness + 1).min(24),
            4 => light.brightness = value,
            5 => light.warmth = light.warmth.saturating_sub(1),
            6 => light.warmth = (light.warmth + 1).min(24),
            7 => light.warmth = value,
            8 => light.brightness = 0,
            9 | 10 => (light.brightness, light.warmth) = PRESETS[usize::from(action) - 8],
            _ => continue,
        }
        down = None;
        report = true;
    }
}
