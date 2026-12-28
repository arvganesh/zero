//! Per-edition reading log owned by Zero. KOReader publishes a single selection
//! and reads back a saved XPointer only when asked to revisit a word.
use super::*;

const WORDS: usize = 48;
const PER_PAGE: usize = 6;
const HERE: u32 = 21;
const FIRST: u32 = 776;
const HEIGHT: u32 = 127;

#[derive(Clone, Copy, Default, PartialEq)]
struct Stats {
    seconds: u32,
    pages: u32,
    samples: u32,
    timed: u32,
}

fn duration(s: u32) -> Label {
    match s {
        0..60 => label!("{} sec", s),
        60..3600 => label!("{} min", s / 60),
        _ => label!("{}h {}m", s / 3600, s % 3600 / 60),
    }
}

impl Stats {
    fn eta(self, pages: u32) -> Label {
        if pages == 0 {
            return label!("Finished");
        }
        let s = (u64::from(self.timed) * u64::from(pages) / u64::from(self.samples)) as u32;
        duration(s)
    }
}

// Layout matches qemu/insights.py. Empty rows retain their slot numbers so
// deleting a word needs only a single small transaction over the UART.
fn slot(id: u32, offset: usize) -> &'static AtomicU32 {
    assert!((1..=32).contains(&id) && offset < 4096);
    let index = (id as usize - 1) * 4096 + offset;
    // SAFETY: aligned words in the reserved half MiB of shared RAM.
    unsafe { &*((0x50280000 + 4 * index) as *const AtomicU32) }
}

#[derive(Clone, Copy)]
struct Entry {
    page: u32,
    learned: bool,
    len: usize,
    xp: usize,
    data: [u8; 320],
}

impl Entry {
    fn read(src: impl Fn(usize) -> &'static AtomicU32) -> Self {
        let mut entry = Self {
            page: src(0).load(Acquire),
            learned: src(1).load(Relaxed) == 1,
            len: src(2).load(Relaxed).min(64) as usize,
            xp: src(3).load(Relaxed).min(256) as usize,
            data: [0; 320],
        };
        if entry.page != 0 {
            for (i, b) in entry
                .data
                .chunks_exact_mut(4)
                .take(16 + entry.xp.div_ceil(4))
                .enumerate()
            {
                b.copy_from_slice(&src(i + 4).load(Relaxed).to_le_bytes());
            }
        }
        entry
    }
    fn term(&self) -> &str {
        core::str::from_utf8(&self.data[..self.len]).unwrap_or("")
    }
    fn persist(&self, device: &mut Reader, id: u32, index: usize, persistent: bool) {
        let base = 4 + index * 84;
        let fields = [
            self.page,
            self.learned as u32,
            self.len as u32,
            self.xp as u32,
        ];
        for (i, v) in fields.iter().enumerate() {
            slot(id, base + i).store(*v, Relaxed);
        }
        for (i, b) in self.data.chunks_exact(4).enumerate() {
            slot(id, base + 4 + i).store(u32::from_le_bytes(b.try_into().unwrap()), Relaxed);
        }
        if !persistent {
            return;
        }
        if self.page == 0 {
            let _ = writeln!(device, "ZEROLOG1 {} D {index}", id - 1);
            return;
        }
        let _ = write!(
            device,
            "ZEROLOG1 {} W {index} {} {} ",
            id - 1,
            self.page,
            self.learned as u32
        );
        for b in self.term().as_bytes() {
            let _ = write!(device, "{b:02x}");
        }
        let _ = write!(device, " ");
        if self.xp == 0 {
            let _ = write!(device, "-");
        }
        for b in &self.data[64..64 + self.xp] {
            let _ = write!(device, "{b:02x}");
        }
        let _ = writeln!(device);
    }
}

pub(super) struct Insights {
    id: u32,
    persistent: bool,
    stats: Stats,
    saved: Stats,
    last_tick: Option<u64>,
    partial: u64,
    dwell: u64,
    location: (u32, u32, u32),
    words: [Entry; WORDS],
    start: usize,
    dirty: Option<usize>,
    removing: Option<usize>,
    message: &'static str,
    expiry: u64,
}
impl Insights {
    pub(super) fn new(id: u32, persistent: bool) -> Self {
        let stats = Stats {
            seconds: slot(id, 0).load(Relaxed),
            pages: slot(id, 1).load(Relaxed),
            samples: slot(id, 2).load(Relaxed),
            timed: slot(id, 3).load(Relaxed),
        };
        Self {
            id,
            persistent,
            stats,
            saved: stats,
            last_tick: None,
            partial: 0,
            dwell: 0,
            location: (0, 0, 0),
            words: core::array::from_fn(|index| Entry::read(|i| slot(id, 4 + index * 84 + i))),
            start: 0,
            dirty: None,
            removing: None,
            message: "",
            expiry: 0,
        }
    }

    fn remember(&mut self) -> &'static str {
        let mut item = Entry::read(|i| {
            word(match i {
                0 => 32,
                1 => 35,
                2 => 33,
                3 => 34,
                _ => 320 + i - 4,
            })
        });
        word(32).store(0, Release);
        item.learned = false;
        if item.term().trim().is_empty() || item.term().chars().any(char::is_control) {
            return "Select one word";
        }
        if item.xp > 0 && (item.data[64] != b'/' || item.data[64..64 + item.xp].contains(&0)) {
            item.xp = 0;
        }
        if self
            .words
            .iter()
            .any(|w| w.page != 0 && w.term().eq_ignore_ascii_case(item.term()))
        {
            return "Already in Vocabulary";
        }
        let Some(i) = self.words.iter().position(|w| w.page == 0) else {
            return "Vocabulary full. Remove a word in Reading stats.";
        };
        self.words[i] = item;
        self.dirty = Some(i);
        self.start = self.words[..i].iter().filter(|e| e.page != 0).count() / PER_PAGE * PER_PAGE;
        "Word saved in Reading stats"
    }

    fn tick(&mut self, now: u64, hz: u64, active: bool) {
        if let Some(prev) = self.last_tick {
            let elapsed = now.wrapping_sub(prev);
            self.partial = self.partial.saturating_add(elapsed);
            self.dwell = self.dwell.saturating_add(elapsed);
            if self.partial >= hz {
                let whole = (self.partial / hz).min(u32::MAX as u64) as u32;
                self.stats.seconds = self.stats.seconds.saturating_add(whole);
                self.partial %= hz;
            }
        }
        self.last_tick = active.then_some(now);
    }

    // Stop at the actual standby boundary. Inferring sleep from a large
    // polling gap would count quick sleep/wake cycles toward the page pace.
    pub(super) fn suspend(&mut self, device: &mut Reader) {
        self.tick(device.ticks(), device.frequency(), false);
        self.checkpoint(device, true);
    }

    fn checkpoint(&mut self, device: &mut Reader, flush: bool) {
        if self.stats != self.saved
            && (flush
                || self.stats.pages != self.saved.pages
                || self.stats.seconds - self.saved.seconds >= 15)
        {
            let Stats {
                seconds,
                pages,
                samples,
                timed,
            } = self.stats;
            for (i, v) in [seconds, pages, samples, timed].iter().enumerate() {
                slot(self.id, i).store(*v, Relaxed);
            }
            if self.persistent {
                let _ = writeln!(
                    device,
                    "ZEROLOG1 {} S {seconds} {pages} {samples} {timed}",
                    self.id - 1
                );
            }
            self.saved = self.stats;
        }
    }

    pub(super) fn update(
        &mut self,
        device: &mut Reader,
        loc: &Location,
        visible: bool,
        leaving: bool,
    ) -> bool {
        let now = device.ticks();
        let hz = device.frequency();
        let active = visible && !leaving && loc.page != 0;
        self.tick(now, hz, active);
        let next = (loc.page, loc.total, loc.font);
        if next != self.location {
            let (page, total, font) = self.location;
            if active && loc.page == page + 1 && total == loc.total && font == loc.font {
                let stats = &mut self.stats;
                stats.pages = stats.pages.saturating_add(1);
                let seconds = self.dwell / hz;
                if (2 * hz..=120 * hz).contains(&self.dwell)
                    && stats.seconds - stats.timed >= seconds as u32
                {
                    stats.timed += seconds as u32;
                    stats.samples += 1;
                }
            }
            self.location = next;
            self.dwell = 0;
        }
        self.checkpoint(device, !active);

        let mut repaint = false;
        if word(5).load(Acquire) == self.id && word(32).load(Acquire) != 0 {
            self.message = self.remember();
            self.expiry = now + 2 * hz;
            repaint = true;
        }
        if let Some(i) = self.dirty.take() {
            self.words[i].persist(device, self.id, i, self.persistent);
        }
        if !self.message.is_empty() && now >= self.expiry {
            self.message = "";
            repaint = true;
        }
        repaint
    }

    pub(super) fn toast(&self, ink: &mut Ink) {
        if !self.message.is_empty() {
            let w = width(LABEL, self.message) + 100;
            ink.pill(636 - w / 2, 1460, w, 100, BLACK);
            ink.center(636, 1523, LABEL, self.message, PAPER);
        }
    }

    fn entries(&self) -> impl Iterator<Item = (usize, &Entry)> {
        self.words
            .iter()
            .enumerate()
            .filter(|(_, item)| item.page != 0)
    }

    pub(super) fn draw(&self, ink: &mut Ink, loc: &Location, left: i32) {
        ink.rect(0, 96, 1272, 1600, PAPER);
        ink.arrow(92, 189, -1, BLACK);
        ink.text(145, 206, HEAD, "Reading stats", BLACK);
        ink.pill(992, 145, 208, 88, BLACK);
        ink.center(1096, 202, BOLD, "Done", PAPER);
        let s = self.stats;
        let pace = if s.samples == 0 {
            label!("—")
        } else {
            duration(s.timed / s.samples)
        };
        ink.rect(72, 275, 1128, 205, 242);
        for (i, (name, value)) in [
            ("Time reading", duration(s.seconds)),
            ("Pages turned", label!("{}", s.pages)),
            ("Per page", pace),
        ]
        .iter()
        .enumerate()
        {
            let x = 260 + i as i32 * 376;
            ink.center(x, 376, HEAD, value.text(), BLACK);
            ink.center(x, 433, LABEL, name, GRAY);
            if i > 0 {
                ink.rect(x - 188, 320, 2, 115, RULE);
            }
        }
        if s.samples == 0 {
            ink.center(
                636,
                563,
                LABEL,
                "Read a page and turn it to see time estimates.",
                GRAY,
            );
        } else {
            let chapter = if left == -1 {
                label!("—")
            } else {
                s.eta(left.max(0) as u32)
            };
            for (x, caption, value) in [
                (72, "To chapter end", chapter),
                (
                    665,
                    "To book end",
                    s.eta(loc.total.saturating_sub(loc.page)),
                ),
            ] {
                ink.text(x, 563, LABEL, caption, GRAY);
                ink.text(
                    x + 523 - width(BOLD, value.text()),
                    563,
                    BOLD,
                    value.text(),
                    BLACK,
                );
            }
        }
        ink.rect(72, 620, 1128, 2, RULE);
        ink.text(72, 706, HEAD, "Vocabulary", BLACK);
        let count = self.entries().count();
        let known = self.entries().filter(|(_, w)| w.learned).count();
        let total = label!("{known} of {count} learned");
        ink.text(
            1200 - width(LABEL, total.text()),
            702,
            LABEL,
            total.text(),
            GRAY,
        );
        if count == 0 {
            ink.book(636, 1022, 62, BLACK);
            ink.center(636, 1184, HEAD, "Build your vocabulary", BLACK);
            ink.center(
                636,
                1256,
                LABEL,
                "Press and hold a word, then tap Save word.",
                GRAY,
            );
            ink.center(
                636,
                1310,
                LABEL,
                "Revisit the passage here as you learn.",
                GRAY,
            );
            return;
        }
        ink.text(72, 760, SMALL, "Tap a word to revisit its passage.", GRAY);
        for (n, (i, w)) in self.entries().skip(self.start).take(PER_PAGE).enumerate() {
            let y = FIRST as i32 + n as i32 * HEIGHT as i32 + 63;
            ink.rect(72, y - 63, 1128, 2, 220);
            ink.fit(72, y + 13, BOLD, w.term(), 540, BLACK);
            if self.removing == Some(i) {
                ink.pill(674, y - 40, 225, 80, 237);
                ink.center(786, y + 12, LABEL, "Cancel", BLACK);
                ink.pill(930, y - 40, 270, 80, BLACK);
                ink.center(1065, y + 12, LABEL, "Remove", PAPER);
            } else {
                ink.center(718, y + 12, SMALL, label!("p. {}", w.page).text(), GRAY);
                ink.pill(827, y - 40, 247, 80, if w.learned { BLACK } else { 237 });
                ink.center(
                    950,
                    y + 12,
                    LABEL,
                    if w.learned { "Learned" } else { "Learning" },
                    if w.learned { PAPER } else { BLACK },
                );
                ink.line(1142, y - 14, 1170, y + 14, 2, GRAY);
                ink.line(1142, y + 14, 1170, y - 14, 2, GRAY);
            }
        }
        if count > PER_PAGE {
            ink.rect(72, 1540, 1128, 2, RULE);
            if self.start > 0 {
                ink.arrow(117, 1612, -1, BLACK);
            }
            if self.start + PER_PAGE < count {
                ink.arrow(1155, 1612, 1, BLACK);
            }
            ink.center(
                636,
                1624,
                LABEL,
                label!(
                    "{} of {}",
                    self.start / PER_PAGE + 1,
                    count.div_ceil(PER_PAGE)
                )
                .text(),
                GRAY,
            );
        }
    }

    pub(super) fn tap(&mut self, x: u32, y: u32) -> u32 {
        let confirming = self.removing.take();
        if y < 270 {
            return if x < 650 {
                13
            } else if x >= 930 {
                0
            } else {
                HERE
            };
        }
        let count = self.entries().count();
        if y >= 1540 {
            if x < 360 {
                self.start = self.start.saturating_sub(PER_PAGE);
            }
            if x > 912 && self.start + PER_PAGE < count {
                self.start += PER_PAGE;
            }
        } else if (FIRST..FIRST + HEIGHT * PER_PAGE as u32).contains(&y) {
            let n = self.start + ((y - FIRST) / HEIGHT) as usize;
            let Some(i) = self.entries().nth(n).map(|(i, _)| i) else {
                return HERE;
            };
            if confirming == Some(i) {
                if x >= 920 {
                    self.words[i].page = 0;
                    self.dirty = Some(i);
                    if self.start + 1 == count {
                        self.start = self.start.saturating_sub(PER_PAGE);
                    }
                }
            } else if x >= 1100 {
                self.removing = Some(i);
            } else if x >= 806 {
                self.words[i].learned = !self.words[i].learned;
                self.dirty = Some(i);
            } else {
                return 1024 + i as u32;
            }
        }
        HERE
    }
}
