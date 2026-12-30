//! Zero owns navigation and the reading controls. KOReader supplies the
//! document surface, pagination, typography, bookmarks and selection gestures.
use super::*;
use core::sync::atomic::{AtomicU32, Ordering::*, fence};

#[path = "room_insights.rs"]
mod insights;

pub(super) fn word(i: usize) -> &'static AtomicU32 {
    assert!(i < 1024);
    // SAFETY: aligned control words in the QEMU-only shared RAM window.
    unsafe { &*((0x50000000 + i * 4) as *const AtomicU32) }
}

#[derive(Clone, Copy, PartialEq)]
pub(super) struct Location {
    pub page: u32,
    pub total: u32,
    pub font: u32,
    pub len: usize,
    pub anchor: [u8; 256],
}
impl Location {
    pub const EMPTY: Self = Self {
        page: 0,
        total: 0,
        font: 0,
        len: 0,
        anchor: [0; 256],
    };

    pub(super) fn request(&self, id: u32) {
        word(16).store(self.page, Relaxed);
        word(17).store(self.font, Relaxed);
        word(18).store(self.len as u32, Relaxed);
        for (i, bytes) in self.anchor.chunks_exact(4).enumerate() {
            word(256 + i).store(u32::from_le_bytes(bytes.try_into().unwrap()), Relaxed);
        }
        word(6).store(0, Release);
        word(1).store(id, Release);
    }

    fn sample(id: u32) -> Option<Self> {
        let seq = word(11).load(Acquire);
        if seq == 0 || seq & 1 != 0 || word(5).load(Acquire) != id {
            return None;
        }
        let mut loc = Self {
            page: word(7).load(Relaxed),
            total: word(9).load(Relaxed),
            font: word(10).load(Relaxed),
            len: word(12).load(Relaxed) as usize,
            ..Self::EMPTY
        };
        if !(1..=loc.total).contains(&loc.page)
            || loc.total > 65535
            || !(12..=255).contains(&loc.font)
            || loc.len > 256
        {
            return None;
        }
        for i in 0..loc.len.div_ceil(4) {
            loc.anchor[i * 4..i * 4 + 4]
                .copy_from_slice(&word(128 + i).load(Relaxed).to_le_bytes());
        }
        fence(SeqCst);
        if word(11).load(Acquire) != seq || word(5).load(Acquire) != id {
            return None;
        }
        loc.anchor[loc.len..].fill(0);
        if loc.len > 0 && (loc.anchor[0] != b'/' || loc.anchor[..loc.len].contains(&0)) {
            loc.len = 0;
            loc.anchor.fill(0);
        }
        Some(loc)
    }
    fn save(&self, device: &mut Reader, id: u32) {
        let _ = write!(
            device,
            "ZEROKO1 {} {} {} {} ",
            id - 1,
            self.page,
            self.total,
            self.font
        );
        if self.len == 0 {
            let _ = write!(device, "-");
        }
        for b in &self.anchor[..self.len] {
            let _ = write!(device, "{b:02x}");
        }
        let _ = writeln!(device);
    }
}

fn send(value: u32) -> bool {
    let head = word(4).load(Relaxed);
    let used = head.wrapping_sub(word(3).load(Acquire));
    let release = value >> 31 != 0 && (value >> 24) & 1 != 0;
    if used >= if release { 64 } else { 63 } {
        return false;
    }
    word(64 + (head as usize & 63)).store(value, Relaxed);
    word(4).store(head.wrapping_add(1), Release);
    true
}

fn toolbar(ink: &mut Ink, title: &str, loc: &Location, left: i32) {
    ink.rect(0, 0, 1272, 96, PAPER);
    ink.arrow(66, 46, -1, BLACK);
    ink.text(110, 59, BOLD, "Zero", BLACK);
    power::gauge(ink, 230, 46);
    let w = width(BOLD, title).min(428);
    let x = 615 - w / 2;
    ink.fit(x, 59, BOLD, title, 428, BLACK);
    if word(28).load(Acquire) != 0 {
        ink.line(x + w + 17, 43, x + w + 27, 53, 2, BLACK);
        ink.line(x + w + 27, 53, x + w + 37, 43, 2, BLACK);
    }
    let caption = chapter_label(left);
    ink.text(
        1210 - width(SMALL, caption.text()),
        56,
        SMALL,
        caption.text(),
        GRAY,
    );
    ink.rect(0, 91, 1272, 5, 218);
    if loc.total > 0 {
        ink.rect(0, 91, (1272 * loc.page / loc.total) as i32, 5, BLACK);
    }
}

const LIMIT: usize = 256 * 1024;

// Only the guest owning this book may publish it. Copy once before issuing
// UART writes so a concurrent highlight cannot split a transaction.
#[inline(never)]
fn checkpoint(device: &mut Reader, id: u32, seq: u32) -> bool {
    let len = word(27).load(Acquire) as usize;
    if !(1..=LIMIT).contains(&len) {
        return seq == word(26).load(Acquire) && word(5).load(Acquire) == id;
    }
    let mut bytes = [0u8; LIMIT];
    for (i, chunk) in bytes.chunks_exact_mut(4).take(len.div_ceil(4)).enumerate() {
        // SAFETY: aligned reads within the second 2 MiB of shared RAM.
        let src = unsafe { &*((0x50220000 + i * 4) as *const AtomicU32) };
        chunk.copy_from_slice(&src.load(Relaxed).to_le_bytes());
    }
    fence(SeqCst);
    if seq != word(26).load(Acquire) || word(5).load(Acquire) != id {
        return false;
    }
    if let Ok(json) = core::str::from_utf8(&bytes[..len])
        && !json.contains(['\n', '\r', '\0'])
    {
        let _ = writeln!(device, "ZERONOTES1 {} {json}", id - 1);
    }
    true
}

#[derive(Clone, Copy, PartialEq, Default)]
struct Tools {
    spacing: u32,
    margin: u32,
    weight: u32,
    face: u32,
    count: u32,
    marked: bool,
}
impl Tools {
    fn read() -> Self {
        Self {
            spacing: word(20).load(Acquire),
            margin: word(21).load(Acquire),
            weight: word(22).load(Acquire),
            face: word(23).load(Acquire),
            count: word(24).load(Acquire),
            marked: word(25).load(Acquire) != 0,
        }
    }
}

// Command ranges carry the actual values to the document renderer. Weight
// uses quarter steps with a bias of twelve to allow lighter text.
const OPTIONS: [(&str, [&str; 4], [u32; 4]); 4] = [
    (
        "Typeface",
        ["Serif", "Sans", "Classic", "Mono"],
        [101, 102, 103, 104],
    ),
    (
        "Line spacing",
        ["90%", "100%", "120%", "140%"],
        [290, 300, 320, 340],
    ),
    (
        "Margins",
        ["Narrow", "Small", "Medium", "Wide"],
        [405, 410, 430, 450],
    ),
    (
        "Weight",
        ["Light", "Regular", "Medium", "Bold"],
        [510, 512, 514, 516],
    ),
];
fn sheet_header(ink: &mut Ink, title: &str) {
    // Fade the last partial line instead of cutting through its glyphs.
    for (i, row) in ink.frame[835 * 1272..915 * 1272]
        .chunks_exact_mut(1272)
        .enumerate()
    {
        for px in row {
            *px = ((*px as usize * (79 - i) + PAPER as usize * i) / 79) as u8;
        }
    }
    ink.rect(0, 915, 1272, 781, PAPER);
    ink.rect(0, 915, 1272, 2, RULE);

    ink.arrow(92, 1012, -1, BLACK);
    ink.text(145, 1029, HEAD, title, BLACK);
    ink.pill(992, 969, 208, 88, BLACK);
    ink.center(1096, 1026, BOLD, "Done", PAPER);
}

fn layout(ink: &mut Ink, tools: Tools) {
    sheet_header(ink, "Page layout");
    ink.pill(667, 969, 288, 88, 237);
    ink.center(811, 1026, BOLD, "Focus", BLACK);
    let selected = [
        tools.face + 100,
        tools.spacing + 200,
        tools.margin + 400,
        tools.weight + 500,
    ];
    for (row, (name, labels, values)) in OPTIONS.iter().enumerate() {
        let y = 1150 + row as i32 * 145;
        ink.rect(72, y - 71, 1128, 2, RULE);
        ink.text(72, y + 13, LABEL, name, BLACK);
        for (col, label) in labels.iter().enumerate() {
            let x = 316 + col as i32 * 225;
            let active = values[col] == selected[row];
            ink.pill(x, y - 46, 209, 92, if active { BLACK } else { 237 });
            ink.center(
                x + 104,
                y + 12,
                LABEL,
                label,
                if active { PAPER } else { BLACK },
            );
        }
    }
}
fn choose(x: u32, y: u32) -> u32 {
    if y < 915 {
        return 0;
    }
    if y < 1079 {
        return if x < 650 {
            13
        } else if x >= 973 {
            0
        } else {
            20
        };
    }
    if !(308..=1216).contains(&x) || y >= 1659 {
        return 14;
    }
    OPTIONS[((y - 1079) / 145) as usize].2[((x - 308) / 225).min(3) as usize]
}

// Two bits per row, persisted for the entire profile. KOReader consumes
// these preferences separately from the input ring, even during reflow.
const FOCUS: [(&str, [&str; 3]); 3] = [
    ("Toolbar", ["Pinned", "Auto hide", "Full screen"]),
    ("Tap for next", ["Right", "Left", "Off"]),
    ("Swipe for next", ["Left", "Right", "Off"]),
];

fn focus_sheet(ink: &mut Ink, flags: u32) {
    sheet_header(ink, "Focus");
    for (row, (name, labels)) in FOCUS.iter().enumerate() {
        let y = 1150 + row as i32 * 145;
        ink.rect(72, y - 71, 1128, 2, RULE);
        ink.text(72, y + 13, LABEL, name, BLACK);
        for (col, label) in labels.iter().enumerate() {
            let x = 330 + col as i32 * 295;
            let active = (flags >> (row * 2)) & 3 == col as u32;
            ink.pill(x, y - 46, 279, 92, if active { BLACK } else { 237 });
            ink.center(
                x + 140,
                y + 12,
                LABEL,
                label,
                if active { PAPER } else { BLACK },
            );
        }
    }
    ink.rect(72, 1514, 1128, 2, RULE);
    ink.text(
        72,
        1578,
        LABEL,
        "Tap the top edge to show reading controls.",
        BLACK,
    );
    ink.text(
        72,
        1634,
        SMALL,
        match flags & 3 {
            1 => "The toolbar hides after four seconds or when you turn a page.",
            2 => "Full screen gives the whole page to your book.",
            _ => "These settings apply to all your EPUBs.",
        },
        GRAY,
    );
}

fn choose_focus(x: u32, y: u32) -> u32 {
    if y < 915 {
        return 0;
    }
    if y < 1079 {
        return if x < 973 { 14 } else { 0 };
    }
    if !(322..1207).contains(&x) || y >= 1514 {
        return 20;
    }
    30 + (y - 1079) / 145 * 3 + (x - 322) / 295
}

// A native sheet over the current frame. Dismissing it copies the latest
// published surface without sending a tap or refreshing the book in Linux.
fn controls(ink: &mut Ink, loc: &Location, dark: bool, tools: Tools) {
    for px in &mut ink.frame[96 * 1272..820 * 1272] {
        *px = (*px as u16 * 3 / 5) as u8;
    }
    ink.rect(0, 820, 1272, 876, PAPER);

    if light::enabled() {
        ink.pill(72, 875, 244, 82, 237);
        light::sun(ink, 122, 916);
        ink.text(175, 929, BOLD, "Light", BLACK);
    } else {
        ink.text(72, 934, HEAD, "Reading", BLACK);
    }
    ink.pill(342, 875, 306, 82, 237);
    ink.center(495, 929, BOLD, "Reading stats", BLACK);
    ink.pill(670, 875, 180, 82, 237);
    ink.center(760, 929, BOLD, "Sleep", BLACK);
    let page = label!(
        "{} / {}  •  {}%",
        loc.page,
        loc.total,
        loc.page * 100 / loc.total.max(1)
    );
    let face = if width(LABEL, page.text()) <= 336 {
        LABEL
    } else {
        SMALL
    };
    ink.text(
        1200 - width(face, page.text()),
        930,
        face,
        page.text(),
        GRAY,
    );
    for (i, caption) in ["Layout", "Search", "Book map", "Page grid"]
        .iter()
        .enumerate()
    {
        let x = 72 + i as i32 * 288;
        ink.pill(x, 987, 264, 95, if i == 0 { BLACK } else { 237 });
        ink.center(
            x + 132,
            1048,
            BOLD,
            caption,
            if i == 0 { PAPER } else { BLACK },
        );
    }
    let x = 1110 * loc.page.saturating_sub(1) / loc.total.saturating_sub(1).max(1);
    ink.rect(81, 1171, 1110, 6, 208);
    ink.rect(81, 1171, x as i32, 6, BLACK);
    ink.dot(81 + x as i32, 1174, 15, BLACK);
    for (col, caption) in ["Previous chapter", "Contents", "Next chapter"]
        .iter()
        .enumerate()
    {
        let x = 72 + col as i32 * 384;
        ink.pill(x, 1230, 360, 88, 237);
        ink.center(x + 180, 1286, LABEL, caption, BLACK);
    }
    ink.rect(72, 1356, 1128, 2, RULE);
    ink.text(76, 1449, LABEL, "Text size", BLACK);
    for (i, text) in ["A–", "A+"].iter().enumerate() {
        let x = 304 + i as i32 * 282;
        ink.pill(x, 1390, 163, 90, 235);
        ink.center(x + 82, 1449, BOLD, text, BLACK);
    }
    ink.center(527, 1449, BOLD, label!("{}", loc.font).text(), BLACK);
    ink.pill(822, 1390, 378, 90, BLACK);
    ink.center(
        1011,
        1448,
        BOLD,
        if dark { "Light mode" } else { "Dark mode" },
        PAPER,
    );
    ink.rect(72, 1517, 1128, 2, RULE);
    let saved = label!("Saved ({})", tools.count);
    let mark = if tools.marked { "Unmark" } else { "Bookmark" };
    for (i, text) in [mark, saved.text(), "Text view", "More"].iter().enumerate() {
        ink.center(213 + i as i32 * 282, 1619, BOLD, text, BLACK);
    }
}

pub(super) enum Exit {
    Home,
    Native,
    Quit,
}

fn action(x: u32, y: u32, loc: &Location) -> u32 {
    match y {
        854..=957 if (60..320).contains(&x) && light::enabled() => 23,
        854..=957 if (320..670).contains(&x) => 21,
        854..=957 if (670..870).contains(&x) => 22,
        958..=1110 => 14 + (x.saturating_sub(60) / 288).min(3),
        1125..=1222 => 65537 + (x.clamp(81, 1191) - 81) * loc.total.saturating_sub(1) / 1110,
        1223..=1348 => [3, 5, 4][(x.saturating_sub(72) / 384).min(2) as usize],
        1360..=1508 => match x {
            280..=477 => 9,
            570..=780 => 10,
            810.. => 11,
            _ => 0,
        },
        1520.. => [6, 7, 12, 8][(x.saturating_sub(72) / 282).min(3) as usize],
        _ => 0,
    }
}

// Both launch and exit deadlines count only time the companion can work.
// The wake frame must be confirmed before the companion resumes.
fn poll(device: &mut Reader, last_input: &mut u64, stats: &mut insights::Insights) -> (u32, u64) {
    let mut sleeping_since = None;
    let event = power::ko_input(device, last_input, |d| {
        stats.suspend(d);
        sleeping_since = Some(d.ticks());
    });
    let asleep = sleeping_since.map_or(0, |since| last_input.wrapping_sub(since));
    (event, asleep)
}

pub(super) fn open(
    device: &mut Reader,
    id: u32,
    title: &str,
    loc: &mut Location,
    dark: &mut bool,
    persistent: bool,
    mut notebook: bool,
) -> Exit {
    loc.request(id);
    let mut last = 0;
    let mut last_metadata = 0;
    let mut last_input = device.ticks();
    let mut start = last_input;
    let mut pressed = false;
    let mut local = None;
    let mut edge_hold = None;
    let mut sheet = 0;
    let mut toolbar_until = 0;
    let mut show_bar = true;
    let mut touch_offset = 96;
    let mut tools = Tools::default();
    let mut journal = 0;
    let mut leaving = None;
    let mut final_flush = false;
    let mut ready = false;
    let mut repaint = true;
    let mut failed = false;
    let mut opening = true;
    let mut report_pending = true;
    let mut stats = insights::Insights::new(id, persistent);
    let _ = writeln!(device, "KO opening book={id}");
    loop {
        // processed() publishes the last contact's frame and metadata.
        let drained = word(29).load(Acquire) == word(4).load(Acquire);
        let seq = word(2).load(Acquire);
        let own = word(5).load(Acquire) == id;
        let can_act = own && word(28).load(Acquire) != 0;
        repaint |= can_act != ready && !opening;
        ready = can_act;
        let metadata = word(11).load(Acquire);
        let notes = word(26).load(Acquire);
        if own && metadata != 0 {
            let next = Tools::read();
            repaint |= tools != next && sheet != 0;
            tools = next;
        }
        let elapsed = device.ticks().wrapping_sub(start);
        let visible =
            own && seq != 0 && (word(7).load(Acquire) != 0 || elapsed > 8 * device.frequency());
        if !failed
            && (word(6).load(Acquire) == id
                || (last_metadata == 0 && elapsed > 45 * device.frequency()))
        {
            failed = true;
            repaint = true;
            sheet = 0;
        }
        // Keep the saved and in-memory positions on the last confirmed page.
        // The stats sheet is opaque, unlike the other reading controls.
        let page = visible && !failed && sheet != 4 && drained && metadata != 0;
        let next = if page && metadata != last_metadata {
            Location::sample(id)
        } else {
            None
        };
        let save_notes = page && persistent && notes != journal && notes & 1 == 0;
        let pending = next.is_some() || save_notes;
        repaint |= pending;
        repaint |= stats.update(
            device,
            loc,
            ready && !opening && !failed && sheet == 0,
            leaving.is_some(),
        );
        // Let KOReader process the last contact before leaving, including
        // an edit immediately followed by Home. Never trap a failed service.
        if let Some((exit, deadline)) = leaving.take() {
            if (drained && !pending) || failed || !own || final_flush {
                return exit;
            }
            let expired = device.ticks() >= deadline;
            if !drained || seq & 1 != 0 {
                if expired {
                    return exit;
                }
                let (_, asleep) = poll(device, &mut last_input, &mut stats);
                leaving = Some((exit, deadline.wrapping_add(asleep)));
                continue;
            }
            // A completed reply can arrive on the final poll. Give it one
            // checked repaint even at timeout, without retrying forever if
            // the shared snapshot changes underneath the copy.
            final_flush = expired;
            leaving = Some((exit, deadline));
        }
        if notebook && leaving.is_none() && ready && last_metadata != 0 && send(7) {
            notebook = false;
        }
        let flags = word(30).load(Acquire);
        let full = word(31).load(Acquire) == 1696;
        if opening && visible {
            toolbar_until = device.ticks() + 4 * device.frequency();
        }
        let bar = !full
            || !visible
            || failed
            || sheet != 0
            || (ready && flags & 3 == 1 && device.ticks() < toolbar_until);
        let bar = bar || (show_bar && local.is_some());
        repaint |= show_bar != bar;
        show_bar = bar;
        // The hidden toolbar only owns quick edge taps. A long press on
        // the top line must still reach KOReader for text selection.
        if let Some((event, deadline)) = edge_hold
            && device.ticks() >= deadline
        {
            edge_hold = None;
            local = None;
            touch_offset = 0;
            pressed = send(event);
        }
        // Keep input live while Linux is writing the frame (odd sequence).
        if (repaint || (visible && seq != last && !failed && sheet != 1))
            && (failed || !visible || seq & 1 == 0)
        {
            // SAFETY: display slot zero is free after the previous complete.
            let mut ink = Ink::new(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
            let left = if visible && !failed {
                word(8).load(Acquire) as i32
            } else {
                -1
            };
            if failed || !visible {
                toolbar(&mut ink, title, loc, left);
                ink.rect(0, 96, 1272, 1600, PAPER);
                ink.book(636, 705, 64, BLACK);
                if failed {
                    ink.center(636, 866, HEAD, "Couldn’t open the book", BLACK);
                    ink.pill(311, 944, 300, 93, BLACK);
                    ink.center(461, 1004, BOLD, "Try again", PAPER);
                    ink.pill(650, 944, 311, 93, 234);
                    ink.center(805, 1004, BOLD, "Text view", BLACK);
                } else {
                    ink.center(636, 868, HEAD, "Opening book…", BLACK);
                    ink.center(636, 944, LABEL, "Tap Zero to return home", GRAY);
                }
            } else {
                // While a sheet covers the bottom of the page, leave
                // space under the toolbar instead of clipping the first line.
                let offset = if full && sheet == 0 { 0 } else { 96 * 1272 };
                unsafe {
                    core::ptr::copy_nonoverlapping(
                        0x50001000 as *const u8,
                        ink.frame.as_mut_ptr().add(offset),
                        SIZE - offset,
                    );
                }
                fence(SeqCst);
                if word(2).load(Acquire) != seq
                    || word(5).load(Acquire) != id
                    || (pending && word(11).load(Acquire) != metadata)
                    || (save_notes && word(26).load(Acquire) != notes)
                {
                    repaint = true;
                    continue;
                }
                last = seq;
                opening = false;
                let loc = next.as_ref().unwrap_or(loc);
                if show_bar {
                    toolbar(&mut ink, title, loc, left);
                }
                if sheet == 1 {
                    controls(&mut ink, loc, *dark, tools);
                } else if sheet == 2 {
                    layout(&mut ink, tools);
                } else if sheet == 3 {
                    focus_sheet(&mut ink, flags);
                } else if sheet == 4 {
                    stats.draw(&mut ink, loc, left);
                } else {
                    stats.toast(&mut ink);
                }
                if persistent && word(27).load(Acquire) as usize > LIMIT {
                    ink.rect(0, 96, 1272, 90, BLACK);
                    ink.center(
                        636,
                        155,
                        LABEL,
                        "Notebook full. Remove a highlight to resume saving.",
                        PAPER,
                    );
                }
            }
            light::apply(*dark);
            if *dark {
                for px in ink.frame.iter_mut() {
                    *px = 255 - *px;
                }
            }
            device.accept(0);
            device.complete();
            repaint = false;
            if visible && !failed {
                // Only publish after the panel confirms this exact snapshot.
                // checkpoint() rechecks the notebook sequence after copying.
                if let Some(next) = next {
                    last_metadata = metadata;
                    if next != *loc {
                        *loc = next;
                        report_pending = true;
                        if persistent {
                            loc.save(device, id);
                        }
                        repaint |=
                            stats.update(device, loc, ready && sheet == 0, leaving.is_some());
                    }
                }
                if save_notes && checkpoint(device, id, notes) {
                    journal = notes;
                }
                let _ = writeln!(
                    device,
                    "KO frame={last} book={id} chapter_left={left} controls={} dark={} layout={},{},{},{} saved={} marked={} focus={flags} full={} bar={}",
                    sheet,
                    *dark as u8,
                    tools.face,
                    tools.spacing,
                    tools.margin,
                    tools.weight,
                    tools.count,
                    tools.marked as u8,
                    full as u8,
                    show_bar as u8
                );
                if last_metadata != 0 && report_pending {
                    let _ = writeln!(
                        device,
                        "KO reading book={id} page={} total={} size={}",
                        loc.page, loc.total, loc.font
                    );
                    report_pending = false;
                }
            }
        }
        if leaving.is_some() {
            continue;
        }
        let (event, asleep) = poll(device, &mut last_input, &mut stats);
        start = start.wrapping_add(asleep);
        let command = if event >> 31 == 0 {
            match event as u8 {
                b'q' => 18,
                b'h' => 19,
                b'v' => 12,
                b'p' => 1,
                b'n' | b' ' => 2,
                b'c' => 5,
                b'b' => 6,
                b'j' => 7,
                b'm' => 8,
                b'-' => 9,
                b'+' => 10,
                b'd' => 11,
                b't' => 13,
                b'a' => 14,
                b'u' => 20,
                b'i' => 21,
                b'L' if light::enabled() && !pressed => 23,
                b'f' => 15,
                b'g' => 16,
                b'w' => 17,
                _ => continue,
            }
        } else {
            let (x, y, kind) = (event & 4095, (event >> 12) & 4095, (event >> 24) & 3);
            if kind == 0 {
                local = None;
                edge_hold = None;
                if sheet != 0 || failed || (y < 96 && (show_bar || ready)) {
                    if !show_bar {
                        edge_hold = Some((event, device.ticks() + device.frequency() / 4));
                    }
                    local = Some((x, y));
                    continue;
                }
                touch_offset = if full { 0 } else { 96 };
                toolbar_until = 0;
                pressed = visible && !opening;
            }
            if let Some((a, b)) = local {
                if kind == 3 || kind == 1 {
                    edge_hold = None;
                }
                if kind == 3 {
                    local = None;
                    continue;
                }
                if kind != 1 {
                    continue;
                }
                local = None;
                let seek = sheet == 1 && (1125..=1222).contains(&b) && (1125..=1222).contains(&y);
                if !seek && (a.abs_diff(x) > 48 || b.abs_diff(y) > 48) {
                    continue;
                }
                if show_bar && y < 96 && x < 290 {
                    leaving = Some((Exit::Home, device.ticks() + device.frequency()));
                    continue;
                }
                if failed {
                    if (930..1060).contains(&y) {
                        if (650..975).contains(&x) {
                            return Exit::Native;
                        }
                        if (300..630).contains(&x) {
                            loc.request(id);
                            start = device.ticks();
                            opening = true;
                            failed = false;
                            report_pending = true;
                            last = 0;
                            last_metadata = 0;
                            repaint = true;
                        }
                    }
                    continue;
                }
                match sheet {
                    4 => stats.tap(x, y),
                    3 => choose_focus(x, y),
                    2 => choose(x, y),
                    1 => action(x, y, loc),
                    _ => 13,
                }
            } else {
                if pressed {
                    let raw = (event & 0xff000000)
                        | (y.min(1695).saturating_sub(touch_offset) << 12)
                        | x.min(1271);
                    if (!send(raw) && kind == 0) || kind == 1 || kind == 3 {
                        pressed = false;
                    }
                }
                continue;
            }
        };
        if matches!(command, 12 | 18 | 19) {
            let exit = match command {
                12 => Exit::Native,
                18 => Exit::Quit,
                _ => Exit::Home,
            };
            if !own || failed || opening {
                return exit;
            }
            leaving = Some((exit, device.ticks() + device.frequency()));
            continue;
        }
        if !ready && sheet == 0 && command != 11 {
            continue;
        }
        if opening || failed {
            continue;
        }
        if command == 23 {
            edge_hold = None;
            stats.suspend(device);
            if light::open(device, *dark) {
                leaving = Some((Exit::Quit, device.ticks() + device.frequency()));
            }
            last_input = device.ticks();
            repaint = true;
            continue;
        }
        if command == 22 {
            stats.suspend(device);
            power::standby(device, "touch");
            last_input = device.ticks();
            continue;
        }
        if command == 21 {
            sheet = 4;
            repaint = true;
            continue;
        }
        if command == 20 {
            sheet = 3;
            repaint = true;
            continue;
        }
        if sheet == 3 && (30..39).contains(&command) {
            let row = (command - 30) / 3 * 2;
            let next = (flags & !(3 << row)) | ((command % 3) << row);
            if flags != next {
                word(30).store(next, Release);
                if persistent {
                    let _ = writeln!(device, "ZEROFOCUS1 {next}");
                }
                repaint = true;
            }
            continue;
        }
        toolbar_until = if command == 0 || command == 13 {
            device.ticks() + 4 * device.frequency()
        } else {
            0
        };
        if command == 13 || command == 14 {
            sheet = if command == 14 {
                2
            } else if sheet == 1 {
                0
            } else {
                1
            };
            repaint = true;
            continue;
        }
        if (sheet == 2 && (100..600).contains(&command))
            || (sheet == 1 && matches!(command, 9 | 10))
        {
            send(command);
            continue;
        }
        if sheet != 0 {
            sheet = 0;
            repaint = true;
        }
        if command == 11 {
            *dark = !*dark;
            repaint = true;
        } else if command != 0 {
            send(command);
        }
    }
}
