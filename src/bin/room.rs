//! Reading room. UI state lives in the unprivileged reader task.
use super::{FRAMES, Reader, book::Book, room_ink::*};
use core::{
    arch::asm,
    cell::Cell,
    fmt::{self, Write},
};
use inklab::{Device, SIZE};

#[path = "room_runtime.rs"]
mod runtime;

#[path = "power.rs"]
mod power;
pub(super) use power::Supply;

type Record = [u8; 8192];
type Anchor = [u16; 3];
const ROWS: usize = 8;
const MAX_MARKS: usize = 48;

struct Label {
    buf: [u8; 96],
    n: usize,
}
impl Write for Label {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        if self.n + s.len() > self.buf.len() {
            return Err(fmt::Error);
        }
        self.buf[self.n..self.n + s.len()].copy_from_slice(s.as_bytes());
        self.n += s.len();
        Ok(())
    }
}
impl Label {
    fn text(&self) -> &str {
        core::str::from_utf8(&self.buf[..self.n]).unwrap()
    }
}
macro_rules! label {($($arg:tt)*)=>{{
    let mut t=Label{buf:[0;96],n:0};write!(t,$($arg)*).unwrap();t
}}}

#[cfg(feature = "sim-stock-return")]
#[path = "room_return.rs"]
mod stock_return;

#[path = "room_light.rs"]
mod light;

#[cfg(feature = "ko-service")]
#[path = "room_ko.rs"]
mod ko;

#[cfg(feature = "ko-service")]
fn warm(state: &State, active: usize) {
    state.ko.request(active as u32 + 1);
}

fn chapter_label(left: i32) -> Label {
    match left {
        -2 => label!("End of book"),
        0 => label!("End of chapter"),
        1 => label!("1 page left in chapter"),
        2..=65535 => label!("{} pages left in chapter", left),
        _ => label!(""),
    }
}

fn num(b: &[u8], i: usize) -> usize {
    u16::from_le_bytes([b[i], b[i + 1]]) as usize
}
fn loc(b: &[u8]) -> Anchor {
    [num(b, 0) as u16, num(b, 2) as u16, num(b, 4) as u16]
}
fn fields(b: &[u8]) -> (&str, &str) {
    let mut iter = b.split(|c| *c == 0);
    let mut part = || core::str::from_utf8(iter.next().unwrap_or_default()).unwrap_or("");
    (part(), part())
}

// Card text has two NUL-terminated UTF-8 fields. Ignore padding and the
// optional state records beyond them.
fn text_pair(b: &[u8]) -> Option<(&str, &str)> {
    let first = b.iter().position(|&x| x == 0)?;
    let rest = &b[first + 1..];
    let second = rest.iter().position(|&x| x == 0)?;
    Some((
        core::str::from_utf8(&b[..first]).ok()?,
        core::str::from_utf8(&rest[..second]).ok()?,
    ))
}

struct Volume<'a> {
    disk: &'a Book,
    title: &'a str,
    author: &'a str,
    chapters: usize,
    clips: usize,
    counts: Anchor,
    failed: Cell<bool>,
}
impl Volume<'_> {
    fn get(&self, record: usize) -> Record {
        let mut b = [0; 8192];
        // A failed read cancels the whole pending screen before it can be
        // submitted or checkpointed. Never use a partial sector as text.
        if !self.failed.get()
            && self.disk.record(record as u32, &mut b).is_some()
            && num(&b, 6) < self.chapters
            && loc(&b)
                .iter()
                .zip(self.counts)
                .all(|(&p, total)| (1..=total).contains(&p))
            && text_pair(&b[8..]).is_some()
        {
            return b;
        }
        self.failed.set(true);
        [0; 8192]
    }
    fn page(&self, size: usize, p: usize) -> Record {
        let start: usize = self.counts[..size].iter().map(|&v| v as usize).sum();
        self.get(1 + self.chapters + self.clips + start + p)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Screen {
    Home,
    Read,
    Contents,
    Notebook,
    Type,
    Clip,
}
use Screen::*;
#[derive(Clone, Copy)]
struct State {
    screen: Screen,
    back: Screen,
    p: usize,
    size: usize,
    dark: bool,
    opened: bool,
    last_ko: bool,
    offset: usize,
    clip: usize,
    marks: [Anchor; MAX_MARKS],
    saved: usize,
    #[cfg(feature = "ko-service")]
    ko: ko::Location,
    full: bool,
    read_only: bool,
}
impl State {
    #[cfg(feature = "ko-service")]
    fn open_ko(
        &mut self,
        device: &mut Reader,
        active: usize,
        title: &str,
        shelf: &Shelf,
        notebook: bool,
    ) -> bool {
        match ko::open(
            device,
            active as u32 + 1,
            title,
            &mut self.ko,
            &mut self.dark,
            shelf.persistent,
            notebook,
        ) {
            ko::Exit::Quit => {
                shelf.checkpoint(device, active, self);
                return true;
            }
            ko::Exit::Native => self.go(Read),
            ko::Exit::Home => {
                self.last_ko = self.ko.page > 0;
                self.go(Home);
            }
        }
        false
    }
    fn total(&self, v: &Volume) -> usize {
        v.counts[self.size] as usize
    }
    fn marked(&self) -> Option<usize> {
        self.marks[..self.saved]
            .iter()
            .position(|m| m[self.size] as usize == self.p)
    }
    fn count(&self, v: &Volume) -> usize {
        if self.screen == Contents {
            v.chapters
        } else {
            self.saved + v.clips
        }
    }
    fn go(&mut self, s: Screen) {
        self.back = self.screen;
        self.screen = s;
        self.offset = 0;
        self.full = false;
        if s == Read {
            self.opened = true;
            self.last_ko = false;
        }
    }
    fn jump(&mut self, v: &Volume, a: Anchor) {
        self.p = (a[self.size] as usize).clamp(1, self.total(v));
        self.go(Read);
    }
    fn toggle(&mut self, v: &Volume) {
        if let Some(i) = self.marked() {
            self.marks.copy_within(i + 1..self.saved, i);
            self.saved -= 1;
        } else if self.saved < MAX_MARKS {
            self.marks[self.saved] = loc(&v.page(self.size, self.p));
            self.saved += 1;
        } else {
            self.go(Notebook);
            self.full = true;
        }
    }
    fn turn(&mut self, v: &Volume, d: i32) {
        match self.screen {
            Read => self.p = (self.p as i32 + d).clamp(1, self.total(v) as i32) as usize,
            Home => self.go(Read),
            Contents | Notebook => {
                let max = self.count(v).saturating_sub(1) / ROWS;
                self.offset =
                    ((self.offset / ROWS) as i32 + d).clamp(0, max as i32) as usize * ROWS;
            }
            _ => {}
        }
    }
    fn resize(&mut self, v: &Volume, size: usize) {
        let a = loc(&v.page(self.size, self.p));
        self.size = size;
        self.p = (a[size] as usize).clamp(1, self.total(v));
    }
    fn tap(&mut self, v: &Volume, x: usize, y: usize) {
        if self.screen == Read {
            if y < 146 {
                match x {
                    0..=205 => self.go(Home),
                    206..=899 => self.go(Contents),
                    900..=1100 => self.go(Type),
                    _ => self.toggle(v),
                }
            } else if y > 1530 {
                self.p = 1 + (x.clamp(81, 1191) - 81) * (self.total(v) - 1) / 1110;
            } else {
                self.turn(v, if x < 636 { -1 } else { 1 });
            }
            return;
        }
        if y >= 1500 && self.screen != Type {
            self.go([Home, Read, Notebook][(x / 424).min(2)]);
            return;
        }
        if y < 140 {
            if self.screen == Type {
                self.go(self.back);
            } else if self.screen == Clip {
                self.screen = Notebook;
            } else if x > 1040 {
                self.go(Type);
            } else {
                self.go(Home);
            }
            return;
        }
        match self.screen {
            Home => {
                if v.title != "The Crossing" && (604..740).contains(&y) && x < 745 {
                    self.go(Contents);
                } else if y < 756 {
                    self.go(Read);
                } else if y < 939 {
                    self.go(Contents);
                } else {
                    let row = (y - 939) / 131;
                    if row < v.chapters.min(4) {
                        self.jump(v, loc(&v.get(2 + row)));
                    }
                }
            }
            Contents | Notebook => {
                if y >= 1340 {
                    self.turn(v, if x < 636 { -1 } else { 1 });
                } else if y >= 336 {
                    let i = self.offset + (y - 336) / 125;
                    if i >= self.count(v) || i >= self.offset + ROWS {
                        return;
                    }
                    if self.screen == Contents {
                        self.jump(v, loc(&v.get(2 + i)));
                    } else if i < self.saved {
                        self.jump(v, self.marks[i]);
                    } else {
                        self.clip = i - self.saved;
                        self.screen = Clip;
                    }
                }
            }
            Clip => {
                if y >= 1290 {
                    self.jump(v, loc(&v.get(2 + v.chapters + self.clip)));
                }
            }
            Type => {
                if (390..620).contains(&y) {
                    self.resize(v, ((x.saturating_sub(72)) / 376).min(2));
                } else if (944..1140).contains(&y) {
                    self.dark = !self.dark;
                } else if y >= 1290 {
                    self.go(Read);
                }
            }
            _ => {}
        }
    }
    fn key(&mut self, v: &Volume, k: u8) -> bool {
        match k {
            b'h' => self.go(Home),
            b'r' | b'\r' => self.go(Read),
            b'c' => self.go(Contents),
            b'j' => self.go(Notebook),
            b'b' => self.toggle(v),
            b't' => {
                if self.screen == Type {
                    self.go(self.back)
                } else {
                    self.go(Type)
                }
            }
            b'd' => self.dark = !self.dark,
            b'n' | b' ' => self.turn(v, 1),
            b'p' => self.turn(v, -1),
            b'+' => self.resize(v, (self.size + 1).min(2)),
            b'-' => self.resize(v, self.size.saturating_sub(1)),
            _ => return false,
        }
        true
    }

    fn draw(&self, v: &Volume, ink: &mut Ink, shelf: &Shelf, states: &[State]) {
        light::apply(self.dark);
        ink.clear(self.dark);
        if self.screen == Read {
            self.reader(v, ink);
        } else {
            ink.rect(0, 137, 1272, 2, BLACK);
            if matches!(self.screen, Type | Clip) {
                ink.arrow(91, 69, -1, BLACK);
                if self.read_only {
                    ink.center(635, 80, SMALL, "Saving disabled", BLACK);
                }
                ink.text(
                    145,
                    80,
                    BOLD,
                    if self.screen == Clip {
                        "Notebook"
                    } else {
                        "Back"
                    },
                    BLACK,
                );
            } else {
                ink.book(103, 68, 33, BLACK);
                ink.text(159, 85, LOGO, "Zero", BLACK);
                power::gauge(ink, 327, 68);
                if self.read_only && self.screen != Home {
                    ink.center(622, 80, SMALL, "Saving disabled", BLACK);
                }
                if self.screen == Home {
                    let offset = if light::enabled() {
                        light::sun(ink, 532, 68);
                        78
                    } else {
                        0
                    };
                    ink.dot(557 + offset, 68, 24, BLACK);
                    ink.dot(568 + offset, 59, 22, PAPER);
                    ink.text(601 + offset, 82, BOLD, "Sleep", BLACK);
                }
                ink.center(905, 82, BOLD, "Library", BLACK);
                ink.center(1155, 84, LOGO, "Aa", BLACK);
            }
            match self.screen {
                Home => self.home(v, ink, shelf, states),
                Type => self.settings(ink),
                Clip => self.detail(v, ink),
                Contents | Notebook => self.list(v, ink),
                _ => {}
            }
            if self.screen != Type {
                ink.rect(0, 1500, 1272, 2, BLACK);
                for (i, (s, t)) in [(Home, "Home"), (Read, "Read"), (Notebook, "Notebook")]
                    .iter()
                    .enumerate()
                {
                    let x = 212 + i as i32 * 424;
                    let selected = self.screen == *s || (*s == Notebook && self.screen == Clip);
                    let c = if selected { BLACK } else { GRAY };
                    if selected {
                        ink.rect(x - 88, 1500, 176, 7, BLACK);
                    }
                    match s {
                        Home => ink.home(x, 1569, c),
                        Read => ink.book(x, 1568, 25, c),
                        _ => ink.mark(x, 1567, selected, c),
                    }
                    ink.center(x, 1650, if selected { BOLD } else { LABEL }, t, c);
                }
            }
        }
    }
    fn home(&self, v: &Volume, ink: &mut Ink, shelf: &Shelf, states: &[State]) {
        #[cfg(feature = "bellatrix-usb")]
        shelf.transfer.draw(ink);
        #[cfg(feature = "sim-stock-return")]
        stock_return::button(ink);
        if v.title == "The Crossing" {
            ink.coast();
        } else {
            ink.rect(0, 139, 1272, 598, 238);
            // A narrow page block behind the jacket, with a single cast shadow.
            library::cover(ink, v.disk, 830, 240, 1);
            for (offset, thickness, color) in [
                (1, 12, PAPER),
                (4, 2, RULE),
                (8, 2, RULE),
                (13, 2, BLACK),
                (15, 10, 204),
            ] {
                ink.rect(
                    1118 + offset,
                    240 + offset,
                    thickness,
                    384 + thickness,
                    color,
                );
                ink.rect(830 + offset, 624 + offset, 288, thickness, color);
            }
            ink.rect(72, 616, 621, 2, RULE);
            ink.list(101, 675, GRAY);
            ink.text(151, 685, LABEL, "Chapters", BLACK);
            ink.arrow(663, 674, 1, BLACK);
        }
        ink.text(
            73,
            233,
            SMALL,
            if self.read_only {
                "PROGRESS WILL NOT BE SAVED"
            } else if self.last_ko || self.opened {
                "CONTINUE READING"
            } else {
                "ON YOUR SHELF"
            },
            GRAY,
        );
        // Give longer titles two lines before truncating, without allocating.
        let mut title = v.title;
        let mut baseline = 339;
        if fitting_prefix(HERO, title, 660).len() == title.len() {
            ink.text(68, baseline, HERO, title, BLACK);
        } else {
            let line = fitting_prefix(HEAD, title, 660);
            if line.len() < title.len()
                && let Some(space) = line.rfind(' ')
            {
                let (first, rest) = title.split_at(space + 1);
                ink.text(70, 297, HEAD, first, BLACK);
                title = rest;
                baseline = 362;
            }
            ink.fit(70, baseline, HEAD, title, 660, BLACK);
        }
        ink.fit(
            73,
            baseline + 60,
            LABEL,
            if v.author.is_empty() {
                "EPUB"
            } else {
                v.author
            },
            if v.title == "The Crossing" { 540 } else { 660 },
            GRAY,
        );
        let progress = self.opened.then(|| (self.p, self.total(v)));
        #[cfg(feature = "ko-service")]
        let progress = if self.last_ko {
            Some((self.ko.page as usize, self.ko.total as usize))
        } else {
            progress
        };
        let action = if progress.is_some() {
            "Resume"
        } else {
            "Start reading"
        };
        let end = 72 + width(BOLD, action) + 132;
        let mid = baseline + 158;
        ink.pill(72, mid - 46, end - 72, 92, BLACK);
        ink.text(107, mid + 12, BOLD, action, PAPER);
        ink.arrow(end - 48, mid, 1, PAPER);
        if let Some((page, total)) = progress {
            let percent = page.min(total) * 100 / total.max(1);
            let x = end + 32;
            ink.rect(x, mid - 3, 100, 6, RULE);
            ink.rect(x, mid - 3, percent as i32, 6, BLACK);
            ink.text(
                x + 120,
                mid + 12,
                BOLD,
                label!("{}%", percent).text(),
                BLACK,
            );
        }
        if shelf.count > 1 {
            shelf.preview(ink, states);
            return;
        }
        ink.text(72, 858, HEAD, "Chapters", BLACK);
        ink.text(1017, 850, LABEL, "View all", BLACK);
        ink.arrow(1178, 839, 1, BLACK);
        ink.rect(72, 911, 1128, 2, BLACK);
        for i in 0..v.chapters.min(4) {
            self.row(v, ink, i, 939 + 131 * i as i32, true);
        }
    }
    fn row(&self, v: &Volume, ink: &mut Ink, i: usize, y: i32, chapter: bool) {
        let item = if chapter {
            v.get(2 + i)
        } else if i < self.saved {
            v.page(self.size, self.marks[i][self.size] as usize)
        } else {
            v.get(2 + v.chapters + i - self.saved)
        };
        let dest = loc(&item)[self.size] as usize;
        let (text, _) = fields(&item[8..]);
        if chapter {
            ink.text(75, y + 75, LABEL, label!("{:02}", i + 1).text(), GRAY);
        } else if i < self.saved {
            ink.mark(97, y + 59, true, BLACK);
        } else {
            ink.text(76, y + 93, HERO, "“", BLACK);
        }
        let label = text.lines().next().unwrap_or("");
        ink.fit(184, y + 76, TEXT, label, 846, BLACK);
        let pg = label!("{}", dest);
        ink.text(
            1195 - width(LABEL, pg.text()),
            y + 75,
            LABEL,
            pg.text(),
            GRAY,
        );
        ink.rect(72, y + 120, 1128, 1, RULE);
    }
    fn list(&self, v: &Volume, ink: &mut Ink) {
        let ch = self.screen == Contents;
        ink.text(
            72,
            246,
            HEAD,
            if ch { "Contents" } else { "Notebook" },
            BLACK,
        );
        if ch {
            ink.fit(74, 303, LABEL, v.title, 1100, GRAY);
        } else {
            let t = label!(
                "{} bookmarks    /    {} KOReader highlights",
                self.saved,
                v.clips
            );
            ink.text(
                74,
                303,
                LABEL,
                if self.full {
                    "Bookmark limit reached. Remove a bookmark to save another."
                } else {
                    t.text()
                },
                GRAY,
            );
        }
        ink.rect(72, 334, 1128, 2, BLACK);
        let n = self.count(v);
        for j in 0..ROWS.min(n.saturating_sub(self.offset)) {
            self.row(v, ink, j + self.offset, 336 + j as i32 * 125, ch);
        }
        if n == 0 {
            ink.mark(636, 630, false, BLACK);
            ink.center(636, 753, HEAD, "Save a page for later", BLACK);
            ink.center(
                636,
                843,
                LABEL,
                "Tap the bookmark in the top right while reading.",
                GRAY,
            );
        } else if n > ROWS {
            if self.offset > 0 {
                ink.arrow(105, 1415, -1, BLACK);
            }
            if self.offset + ROWS < n {
                ink.arrow(1167, 1415, 1, BLACK);
            }
            ink.center(
                636,
                1425,
                LABEL,
                label!("{} / {}", 1 + self.offset / ROWS, n.div_ceil(ROWS)).text(),
                GRAY,
            );
        }
    }
    fn reader(&self, v: &Volume, ink: &mut Ink) {
        let page = v.page(self.size, self.p);
        let ch = num(&page, 6);
        let heading = v.get(2 + ch);
        let title = fields(&heading[8..]).0;
        let first = loc(&heading)[self.size] as usize == self.p;
        ink.home(97, 75, BLACK);
        ink.list(253, 74, BLACK);
        let caption = if self.read_only {
            "Saving disabled"
        } else {
            v.title
        };
        let available = if light::enabled() {
            light::sun(ink, 678, 74);
            305
        } else {
            415
        };
        ink.fit(312, 85, LABEL, caption, available, GRAY);
        power::gauge(ink, 758, 74);
        ink.center(1000, 90, LOGO, "Aa", BLACK);
        ink.mark(1170, 75, self.marked().is_some(), BLACK);
        ink.rect(80, 137, 1112, 1, RULE);
        let mut y = if first {
            ink.text(94, 214, SMALL, label!("CHAPTER {:02}", ch + 1).text(), GRAY);
            ink.fit(91, 292, HEAD, title, 1080, BLACK);
            331
        } else {
            160
        };
        let leading = [46, 53, 63][self.size];
        for line in fields(&page[8..]).0.lines() {
            if line.is_empty() {
                y += leading / 3;
                continue;
            }
            y += leading;
            ink.text(96, y, 3 + self.size, line, BLACK);
        }
        ink.rect(81, 1578, 1110, 5, 204);
        let end = (self.p * 1110 / self.total(v)) as i32;
        ink.rect(81, 1578, end, 5, BLACK);
        ink.dot(81 + end, 1580, 9, BLACK);
        ink.text(
            81,
            1650,
            LABEL,
            label!("Page {} of {}", self.p, self.total(v)).text(),
            GRAY,
        );
        let next = if ch + 1 < v.chapters {
            v.disk
                .record_prefix((3 + ch) as u32)
                .filter(|prefix| num(prefix, 6) == ch + 1)
                .map(|prefix| num(&prefix, 2 * self.size))
                .filter(|&p| p > self.p && p <= self.total(v))
        } else {
            Some(0)
        };
        if let Some(start) = next {
            let left = runtime::chapter(self.p, start, self.total(v));
            ink.center(636, 1650, LABEL, chapter_label(left).text(), GRAY);
        }
        let pct = label!("{}%", self.p * 100 / self.total(v));
        ink.text(
            1191 - width(LABEL, pct.text()),
            1650,
            LABEL,
            pct.text(),
            GRAY,
        );
    }
    fn settings(&self, ink: &mut Ink) {
        ink.text(72, 250, HEAD, "Reading preferences", BLACK);
        ink.text(76, 360, SMALL, "TEXT SIZE", GRAY);
        for (i, title) in ["Small", "Medium", "Large"].iter().enumerate() {
            let x = 75 + i as i32 * 376;
            let on = i == self.size;
            ink.rect(x, 403, 348, 192, BLACK);
            if !on {
                ink.rect(x + 3, 406, 342, 186, PAPER);
            }
            let c = if on { PAPER } else { BLACK };
            ink.center(x + 174, 494, 3 + i, "Aa", c);
            ink.center(x + 174, 554, LABEL, title, c);
        }
        ink.text(76, 714, SMALL, "PREVIEW", GRAY);
        ink.text(
            76,
            807,
            3 + self.size,
            "The sky is a little brighter now.",
            BLACK,
        );
        ink.text(76, 872, 3 + self.size, "A breeze turns the leaves.", BLACK);
        ink.rect(76, 954, 1120, 2, RULE);
        ink.text(76, 1051, TEXT, "Dark background", BLACK);
        ink.pill(1070, 999, 120, 64, if self.dark { BLACK } else { 136 });
        ink.dot(if self.dark { 1157 } else { 1102 }, 1031, 25, PAPER);
        ink.rect(76, 1110, 1120, 2, RULE);
        light::row(ink, self.dark);
        ink.pill(76, 1320, 1120, 106, BLACK);
        ink.center(636, 1386, BOLD, "Return to book", PAPER);
    }
    fn detail(&self, v: &Volume, ink: &mut Ink) {
        let entry = v.get(2 + v.chapters + self.clip);
        let (quote, note) = fields(&entry[8..]);
        ink.text(76, 247, SMALL, "KOREADER HIGHLIGHT", GRAY);
        ink.rect(78, 292, 5, 459, BLACK);
        for (text, mut y, n, x) in [(quote, 344, 8, 119), (note, 912, 6, 80)] {
            if y == 912 && !note.is_empty() {
                ink.text(80, 829, SMALL, "NOTE", GRAY);
            }
            let mut rest = text;
            for i in 0..n {
                let mut cut = 0;
                let mut total = 0;
                for (j, c) in rest.char_indices() {
                    total += width(TEXT, &rest[j..j + c.len_utf8()]);
                    if total > 1050 {
                        break;
                    }
                    cut = j + c.len_utf8();
                }
                if cut < rest.len() && i + 1 == n {
                    ink.fit(x, y, TEXT, rest, 1050, BLACK);
                    break;
                }
                if cut < rest.len() {
                    cut = rest[..cut].rfind(' ').unwrap_or(cut);
                }
                ink.text(x, y, TEXT, &rest[..cut], BLACK);
                rest = rest[cut..].trim_start();
                y += 55;
                if rest.is_empty() {
                    break;
                }
            }
        }
        ink.pill(76, 1320, 1120, 106, BLACK);
        ink.center(
            636,
            1386,
            BOLD,
            label!("Open page {}", loc(&entry)[self.size]).text(),
            PAPER,
        );
    }
}

#[path = "room_library.rs"]
mod library;
use library::{Action, Shelf};
pub fn run(device: &mut Reader) {
    loop {
        if let Some(book) = Book::mount() {
            #[cfg(feature = "ram-shelf")]
            let _ = writeln!(device, "PASS RAM shelf records={}", book.pages);
            library::run(device, &book);
            return;
        }
        if !library::retry(device, library::Fault::Volume) {
            return;
        }
    }
}
#[cfg(not(any(feature = "sim-live-watch", feature = "sim-toprgu")))]
fn input() -> u32 {
    let e: u32;
    // SAFETY: SVC 3 returns a UART key or a packed touch sample.
    unsafe {
        asm!("svc #3",out("r0")e,out("r1")_,out("r2")_,options(nostack));
    }
    e
}
impl State {
    const fn new() -> Self {
        Self {
            screen: Home,
            back: Home,
            p: 1,
            size: 1,
            dark: false,
            opened: false,
            last_ko: false,
            offset: 0,
            clip: 0,
            marks: [[0; 3]; MAX_MARKS],
            saved: 0,
            #[cfg(feature = "ko-service")]
            ko: ko::Location::EMPTY,
            full: false,
            read_only: cfg!(feature = "sim-read-only"),
        }
    }
}
fn read_book(
    device: &mut Reader,
    disk: &Book,
    s: &mut State,
    active: usize,
    shelf: &mut Shelf,
    states: &mut [State],
) -> Action {
    let mut header = [0; 8192];
    if disk.record(1, &mut header).is_none() || &header[..8] != b"INKROOM1" {
        return Action::InvalidBook;
    }
    let Some((title, author)) = text_pair(&header[18..1536]) else {
        return Action::InvalidBook;
    };
    let v = Volume {
        disk,
        title,
        author,
        chapters: num(&header, 8),
        clips: num(&header, 10),
        counts: loc(&header[12..]),
        failed: Cell::new(false),
    };
    if title.is_empty()
        || v.chapters == 0
        || v.counts.contains(&0)
        || 1 + v.chapters
            + v.clips
            + v.counts.iter().map(|&p| p as usize).sum::<usize>()
            + library::STRIPS as usize
            != disk.pages as usize
    {
        return Action::InvalidBook;
    }
    let mut press = None;
    #[cfg(feature = "bellatrix-usb")]
    let mut attachment = 0;
    #[cfg(feature = "bellatrix-usb")]
    let connector = || {
        #[cfg(feature = "bellatrix-cable")]
        {
            crate::cable::read()
        }
        #[cfg(not(feature = "bellatrix-cable"))]
        {
            0
        }
    };

    loop {
        // SAFETY: reader owns display slot 0 until submission. Storage uses its own page.
        let mut ink = Ink::new(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
        // If an input action itself failed to load an anchor, discard
        // that incomplete edit. A render failure can retry the same page.
        let invalid_action = v.failed.get();
        if !invalid_action {
            states[active] = *s;
            s.draw(&v, &mut ink, shelf, states);
        }
        if v.failed.replace(false) {
            if !library::retry(device, library::Fault::Record) {
                return Action::Quit;
            }
            if invalid_action {
                *s = states[active];
            }
            continue;
        }
        device.accept(0);
        while device.busy() {}
        device.complete();
        // The previous Home frame already confirmed this reading state.
        // Show the progress frame before entering the bounded USB service.
        #[cfg(feature = "bellatrix-usb")]
        if let library::Transfer::Receiving(word) = shelf.transfer {
            #[cfg(feature = "bellatrix-cable")]
            if let Err(mode) = crate::cable::request(word) {
                shelf.transfer.deny(device, mode);
                continue;
            }
            return Action::Import(word);
        }
        // Never save a page whose display transfer was not confirmed.
        // Complete the journal transaction before dispatching input or sleep.
        #[cfg(feature = "ram-shelf")]
        if !s.read_only
            && let Err(reason) = shelf.commit_journal(device, active, s)
        {
            // A timed-out write might still land. Freeze every edition on
            // this channel until a cold start can inspect both copies again.
            let _ = writeln!(
                device,
                "JOURNAL unconfirmed book={} reason={reason}",
                active + 1
            );
            for state in states.iter_mut() {
                state.read_only = true;
            }
            s.read_only = true;
            continue;
        }
        shelf.checkpoint(device, active, s);
        let _ = writeln!(
            device,
            "ROOM {:?} page={} size={} dark={} marks={} clips={} book={}",
            s.screen,
            s.p,
            s.size,
            s.dark,
            s.saved,
            v.clips,
            active + 1
        );
        #[cfg(feature = "sim-toprgu")]
        if s.screen == Home {
            crate::inherited::home();
        }
        #[cfg(feature = "sim-boot-watch")]
        if s.screen == Home {
            // Only after the first successful Home transfer and checkpoint.
            device.boot_ack.home();
        }
        loop {
            let e = power::input(device);
            if e & 0x80000000 == 0 {
                if e == u32::from(b'L') && light::enabled() {
                    press = None;
                    if light::open(device, s.dark) {
                        return Action::Quit;
                    }
                    break;
                }
                if e == b'q' as u32 {
                    return Action::Quit;
                }
                #[cfg(feature = "bellatrix-usb")]
                if s.screen == Home
                    && e == u32::from(b'U')
                    && shelf.transfer.start(device, connector())
                {
                    break;
                }
                #[cfg(feature = "ko-service")]
                if e == b'k' as u32
                    || (s.screen == Home && matches!(e as u8, b'r' | b'\r' | b'n' | b' ' | b'j'))
                {
                    if s.open_ko(device, active, title, shelf, e == u32::from(b'j')) {
                        return Action::Quit;
                    }
                    break;
                }
                if e == b'v' as u32 {
                    s.go(Read);
                    break;
                }
                if e == b'l' as u32 {
                    return Action::Browse;
                }
                if s.key(&v, e as u8) {
                    break;
                }
            } else {
                let (x, y) = ((e & 4095) as usize, ((e >> 12) & 4095) as usize);
                match (e >> 24) & 3 {
                    0 => {
                        #[cfg(feature = "bellatrix-usb")]
                        if s.screen == Home && library::Transfer::hit(x, y) {
                            attachment = connector();
                        }
                        press = Some((x, y));
                    }
                    1 => {
                        if let Some((a, b)) = press.take() {
                            let dx = x.abs_diff(a);
                            let dy = y.abs_diff(b);
                            if dx <= 48 && dy <= 48 {
                                #[cfg(feature = "bellatrix-usb")]
                                if s.screen == Home && library::Transfer::hit(x, y) {
                                    if library::Transfer::hit(a, b)
                                        && shelf.transfer.start(device, attachment)
                                    {
                                        break;
                                    }
                                    continue;
                                }
                                #[cfg(feature = "sim-stock-return")]
                                if s.screen == Home
                                    && (stock_return::hit(a, b) || stock_return::hit(x, y))
                                {
                                    if stock_return::hit(a, b) && stock_return::hit(x, y) {
                                        if stock_return::open(device, s.dark, states) {
                                            return Action::Quit;
                                        }
                                        break;
                                    }
                                    continue;
                                }
                                let on_light = |x: usize, y: usize| match s.screen {
                                    Home => y < 137 && (484..600).contains(&x),
                                    Read => y < 137 && (625..735).contains(&x),
                                    Type => (1140..1280).contains(&y) && (76..1196).contains(&x),
                                    _ => false,
                                };
                                if light::enabled() && (on_light(x, y) || on_light(a, b)) {
                                    if on_light(x, y) && on_light(a, b) {
                                        if light::open(device, s.dark) {
                                            return Action::Quit;
                                        }
                                        break;
                                    }
                                    continue;
                                }
                                if s.screen == Home && y < 137 && (484..767).contains(&x) {
                                    power::standby(device, "touch");
                                    continue;
                                }
                                if y < 137
                                    && (767..=1040).contains(&x)
                                    && !matches!(s.screen, Read | Type | Clip)
                                {
                                    return Action::Browse;
                                }
                                if s.screen == Home && shelf.count > 1 && (756..1500).contains(&y) {
                                    if y < 895 {
                                        return Action::Browse;
                                    }
                                    if let Some(id) = shelf.pick(x) {
                                        return Action::ReadBook(id);
                                    }
                                    continue;
                                }
                                #[cfg(feature = "ko-service")]
                                if (s.screen == Home && y >= 1500 && x >= 848)
                                    || (s.screen == Home
                                        && (140..756).contains(&y)
                                        && !(v.title != "The Crossing" && y >= 604 && x < 745))
                                    || (y >= 1500
                                        && (424..848).contains(&x)
                                        && !matches!(s.screen, Read | Type))
                                {
                                    if s.open_ko(
                                        device,
                                        active,
                                        title,
                                        shelf,
                                        y >= 1500 && x >= 848,
                                    ) {
                                        return Action::Quit;
                                    }
                                    break;
                                }
                                s.tap(&v, x, y);
                                break;
                            }
                            if dx >= 128 && dx > dy {
                                s.turn(&v, if x < a { 1 } else { -1 });
                                break;
                            }
                        }
                    }
                    2 => (),
                    _ => press = None,
                }
            }
        }
    }
}
