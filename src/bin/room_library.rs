//! Touch shelf. The card holds independent volumes, each with a grayscale jacket.
use super::*;

#[cfg(feature = "ram-shelf")]
#[path = "room_journal.rs"]
mod journal;
#[path = "room_organize.rs"]
mod organize;
#[path = "room_state.rs"]
mod persistence;
use organize::{Organizer, Panel, Scope};

const ROWS_PER_PAGE: usize = 4;
const TOP: usize = 434;
const ROW: usize = 258;
pub(super) const STRIPS: u32 = 8;

pub(super) enum Action {
    Quit,
    InvalidBook,
    Browse,
    ReadBook(usize),
    #[cfg(feature = "bellatrix-usb")]
    Import(u32),
}

#[cfg(feature = "bellatrix-usb")]
#[derive(Clone, Copy, PartialEq)]
pub(super) enum Transfer {
    Ready,
    Full,
    Receiving(u32),
    #[cfg(feature = "bellatrix-cable")]
    Denied(inklab::connector::Mode),
    Added(usize),
    Failed,
}

#[cfg(feature = "bellatrix-usb")]
impl Transfer {
    pub fn hit(x: usize, y: usize) -> bool {
        (520..888).contains(&x) && (777..879).contains(&y)
    }

    pub fn start(&mut self, device: &mut Reader, before: u32) -> bool {
        match self {
            Self::Ready => {}
            #[cfg(feature = "bellatrix-cable")]
            Self::Denied(inklab::connector::Mode::DetectorFault) => return false,
            #[cfg(feature = "bellatrix-cable")]
            Self::Denied(_) => {}
            _ => return false,
        }
        #[cfg(feature = "bellatrix-cable")]
        match crate::cable::request(before) {
            Ok(word) => *self = Self::Receiving(word),
            Err(mode) => self.deny(device, mode),
        }
        #[cfg(not(feature = "bellatrix-cable"))]
        {
            let _ = (device, before);
            *self = Self::Receiving(0);
        }
        true
    }

    #[cfg(feature = "bellatrix-cable")]
    pub fn deny(&mut self, device: &mut Reader, mode: inklab::connector::Mode) {
        use inklab::connector::Mode;
        let reason = match mode {
            Mode::DetectorFault => "detector-fault",
            Mode::Offline => "offline",
            Mode::PowerOnly => "power-only",
            _ => "blocked",
        };
        *self = Self::Denied(mode);
        let _ = writeln!(device, "USB denied {reason}");
    }

    pub fn draw(self, ink: &mut Ink) {
        match self {
            Self::Ready => {
                ink.pill(531, 784, 346, 88, BLACK);
                ink.pill(534, 787, 340, 82, PAPER);
                ink.rect(579, 810, 4, 36, BLACK);
                ink.rect(563, 826, 36, 4, BLACK);
                ink.center(724, 840, BOLD, "Import books", BLACK);
            }
            Self::Full => ink.center(704, 840, LABEL, "Library full", GRAY),
            #[cfg(feature = "bellatrix-cable")]
            Self::Denied(inklab::connector::Mode::DetectorFault) => {
                ink.center(704, 819, BOLD, "USB paused", BLACK);
                ink.center(704, 856, SMALL, "Restart to import", GRAY);
            }
            #[cfg(feature = "bellatrix-cable")]
            Self::Denied(mode) => {
                use inklab::connector::Mode;
                let status = match mode {
                    Mode::Offline => "No cable",
                    Mode::PowerOnly => "Power only",
                    _ => "USB unavailable",
                };
                ink.pill(531, 777, 346, 102, 232);
                ink.center(704, 819, BOLD, status, BLACK);
                ink.center(704, 856, SMALL, "Retry import", GRAY);
            }
            Self::Receiving(_) => ink.center(704, 840, BOLD, "Receiving books…", BLACK),
            Self::Added(n) => {
                let label = label!("Added {} {}", n, if n == 1 { "book" } else { "books" });
                ink.center(704, 840, BOLD, label.text(), BLACK);
            }
            Self::Failed => {
                ink.center(704, 823, BOLD, "Transfer failed", BLACK);
                ink.center(704, 863, SMALL, "Library unchanged", GRAY);
            }
        }
    }
}

pub(super) struct Shelf<'a> {
    disk: &'a Book,
    index: &'a Record,
    pub count: usize,
    recent: [usize; 32],
    pub(super) persistent: bool,
    #[cfg(feature = "ram-shelf")]
    journals: [Option<journal::Journal>; 32],
    #[cfg(feature = "ram-shelf")]
    sequence: Cell<Option<u32>>,
    #[cfg(feature = "bellatrix-usb")]
    pub(super) transfer: Transfer,
}

impl Shelf<'_> {
    fn book(&self, i: usize) -> Option<Book> {
        if i >= self.count {
            return None;
        }
        self.disk.slice(
            num(self.index, 10 + i * 2) as u32,
            num(self.index, 12 + i * 2) as u32,
        )
    }

    pub fn pick(&self, x: usize) -> Option<usize> {
        let col = x / 424;
        (col < self.count.min(3)).then(|| self.recent[col])
    }

    fn promote(&mut self, id: usize) {
        if let Some(at) = self.recent[..self.count].iter().position(|&i| i == id) {
            self.recent[..=at].rotate_right(1);
        }
    }

    pub fn preview(&self, ink: &mut Ink, states: &[State]) {
        ink.text(72, 853, HEAD, "Your library", BLACK);
        ink.text(1016, 845, LABEL, "View all", BLACK);
        ink.arrow(1178, 834, 1, BLACK);
        for (col, &id) in self.recent[..self.count.min(3)].iter().enumerate() {
            let Some(b) = self.book(id) else {
                continue;
            };
            let mut header = [0; 8192];
            if b.record(1, &mut header).is_none() {
                continue;
            }
            let (title, author) = fields(&header[18..]);
            let x = 80 + (col as i32) * 407;
            cover(ink, &b, x, 906, 1);
            ink.fit(x, 1358, BOLD, title, 344, BLACK);
            let s = &states[id];
            let caption = if s.opened {
                let total = num(&header, 12 + 2 * s.size);
                label!("Page {} of {}", s.p, total)
            } else {
                label!("")
            };
            let detail = if s.opened {
                caption.text()
            } else if author.is_empty() {
                "EPUB"
            } else {
                author
            };
            #[cfg(feature = "ko-service")]
            let ko_label = label!("Page {} of {}", s.ko.page, s.ko.total);
            #[cfg(feature = "ko-service")]
            let detail = if s.last_ko { ko_label.text() } else { detail };
            ink.fit(x, 1411, LABEL, detail, 338, GRAY);
            #[cfg(feature = "ko-service")]
            if s.last_ko {
                ink.rect(x, 1440, 288, 5, 221);
                ink.rect(
                    x,
                    1440,
                    (288 * s.ko.page / s.ko.total.max(1)) as i32,
                    5,
                    BLACK,
                );
            }
            if s.opened && !s.last_ko {
                ink.rect(x, 1440, 288, 5, 221);
                ink.rect(
                    x,
                    1440,
                    (s.p * 288 / num(&header, 12 + 2 * s.size).max(1)).min(288) as i32,
                    5,
                    BLACK,
                );
            }
        }
    }
}

// Eight 288 x 48 strips. Downsample by two for list thumbnails.
pub(super) fn cover(ink: &mut Ink, book: &Book, x: i32, y: i32, step: usize) {
    if book.pages <= STRIPS {
        return;
    }
    let w = (288 / step) as i32;
    let h = (384 / step) as i32;
    ink.rect(x + 5, y + 6, w, h, 210);
    ink.rect(x - 1, y - 1, w + 2, h + 2, BLACK);
    let mut data = [0; 8192];
    for strip in 0..STRIPS {
        if book
            .record(book.pages - STRIPS + 1 + strip, &mut data)
            .is_none()
        {
            return;
        }
        for j in (0..48).step_by(step) {
            let dst = (y as usize + (strip as usize * 48 + j) / step) * 1272 + x as usize;
            let row = &mut ink.0[dst..dst + w as usize];
            for (i, px) in row.iter_mut().enumerate() {
                let src = j * 288 + i * step;
                let b = data[src / 2];
                *px = if src.is_multiple_of(2) {
                    b >> 4
                } else {
                    b & 15
                } * 17;
            }
        }
    }
    ink.rect(x + 3, y, 2, h, 51);
    ink.rect(x + 6, y, 1, h, 187);
}

#[derive(Copy, Clone, Debug, PartialEq)]
enum Filter {
    All = 0,
    Reading = 1,
    Unread = 2,
}

#[derive(Clone, Copy)]
struct View {
    filter: Filter,
    az: bool,
}

impl View {
    fn visible(
        self,
        shelf: &Shelf,
        states: &[State],
        org: &Organizer,
        ids: &mut [usize; 32],
    ) -> usize {
        let mut n = 0;
        for i in 0..shelf.count {
            let id = if self.az && org.scope != Scope::History {
                shelf.index[12 + 2 * shelf.count + i] as usize
            } else {
                shelf.recent[i]
            };
            let Some(s) = states.get(id) else {
                continue;
            };
            let reading = s.opened;
            #[cfg(feature = "ko-service")]
            let reading = reading || s.ko.page > 0;
            if org.includes(id, reading)
                && (org.scope == Scope::History
                    || self.filter == Filter::All
                    || (self.filter == Filter::Reading) == reading)
            {
                ids[n] = id;
                n += 1;
            }
        }
        n
    }

    fn header(self, ink: &mut Ink, count: usize, start: usize, org: &Organizer) {
        ink.0.fill(PAPER);
        ink.arrow(89, 68, -1, BLACK);
        ink.text(144, 80, BOLD, "Home", BLACK);
        org.search_button(ink);
        if org.scope != Scope::History {
            let order = if self.az { "Title A–Z" } else { "Recent" };
            ink.text(1199 - width(BOLD, order), 80, BOLD, order, BLACK);
            let left = 1140 - width(BOLD, order);
            for i in 0..3 {
                ink.rect(left, 52 + i * 12, 38 - 10 * i, 4, BLACK);
            }
        }
        ink.rect(0, 137, 1272, 2, BLACK);
        ink.fit(68, 265, HERO, org.title(), 804, BLACK);
        let label = if count > ROWS_PER_PAGE {
            label!(
                "{}–{} of {} books",
                start + 1,
                (start + ROWS_PER_PAGE).min(count),
                count
            )
        } else {
            label!("{} {}", count, if count == 1 { "book" } else { "books" })
        };
        ink.text(
            1200 - width(LABEL, label.text()),
            260,
            LABEL,
            label.text(),
            GRAY,
        );
        ink.rect(72, 419, 1128, 2, RULE);
        if org.scope == Scope::History {
            ink.text(72, 378, LABEL, "Most recently opened", GRAY);
        } else {
            for (i, (text, f)) in [
                ("All books", Filter::All),
                ("Reading", Filter::Reading),
                ("Unread", Filter::Unread),
            ]
            .iter()
            .enumerate()
            {
                let x = 260 + i as i32 * 376;
                if self.filter == *f {
                    ink.center(x, 378, BOLD, text, BLACK);
                    ink.rect(x - 188, 414, 376, 7, BLACK);
                } else {
                    ink.center(x, 378, LABEL, text, GRAY);
                }
            }
        }
        if count == 0 {
            ink.book(636, 815, 69, GRAY);
            let (msg, action) = org.empty(self.filter);
            ink.center(636, 970, HEAD, msg, BLACK);
            ink.pill(452, 1051, 368, 96, BLACK);
            ink.center(636, 1111, BOLD, action, PAPER);
        }
    }
}

fn browse(
    device: &mut Reader,
    shelf: &Shelf,
    states: &[State],
    active: usize,
    view: &mut View,
    org: &mut Organizer,
) -> Option<(usize, Screen)> {
    let mut ids = [0; 32];
    let n = view.visible(shelf, states, org, &mut ids);
    let mut start =
        ids[..n].iter().position(|&i| i == active).unwrap_or(0) / ROWS_PER_PAGE * ROWS_PER_PAGE;
    let mut press = None;
    loop {
        let n = view.visible(shelf, states, org, &mut ids);
        // SAFETY: display slot is free after complete and belongs to this task.
        let mut ink = Ink(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
        start = start.min(n.saturating_sub(1) / ROWS_PER_PAGE * ROWS_PER_PAGE);
        if org.panel != Panel::Books {
            org.draw(&mut ink, shelf);
        } else {
            view.header(&mut ink, n, start, org);
            for (row, &id) in ids[..n].iter().skip(start).take(ROWS_PER_PAGE).enumerate() {
                let s = &states[id];
                let mut header = [0; 8192];
                let b = shelf.book(id)?;
                b.record(1, &mut header)?;
                let (title, author) = fields(&header[18..]);
                let y = (TOP + row * ROW) as i32;
                if row != 0 {
                    ink.rect(72, y, 1128, 2, RULE);
                }
                cover(&mut ink, &b, 78, y + 30, 2);
                ink.fit(271, y + 89, LOGO, title, 786, BLACK);
                ink.fit(
                    273,
                    y + 145,
                    LABEL,
                    if author.is_empty() { "EPUB" } else { author },
                    786,
                    GRAY,
                );
                let total = num(&header, 12 + 2 * s.size);
                let progress = if s.opened {
                    label!(
                        "Page {} of {}    •    {}%",
                        s.p,
                        total,
                        s.p * 100 / total.max(1)
                    )
                } else {
                    label!("{} pages", total)
                };
                #[cfg(feature = "ko-service")]
                let progress = if s.last_ko {
                    label!(
                        "Page {} of {}    •    {}%",
                        s.ko.page,
                        s.ko.total,
                        s.ko.page * 100 / s.ko.total.max(1)
                    )
                } else {
                    progress
                };
                ink.text(274, y + 198, SMALL, progress.text(), GRAY);
                org.row(&mut ink, id, y);
            }
            ink.rect(0, 1500, 1272, 2, BLACK);
            if start > 0 {
                ink.arrow(106, 1595, -1, BLACK);
            }
            if start + ROWS_PER_PAGE < n {
                ink.arrow(1165, 1595, 1, BLACK);
            }
            org.tabs(&mut ink);
        }
        light::apply(states[active].dark);
        if states[active].dark {
            for p in ink.0.iter_mut() {
                *p = 255 - *p;
            }
        }
        device.accept(0);
        while device.busy() {}
        device.complete();
        if org.panel == Panel::Books {
            shelf.save_view(device, *view);
            let _ = writeln!(
                device,
                "ROOM Library books={} first={} active={} filter={:?} az={} scope={:?}",
                n,
                start + 1,
                active + 1,
                view.filter,
                view.az,
                org.scope
            );
        } else {
            let _ = writeln!(device, "ROOM Organize panel={:?}", org.panel);
        }
        loop {
            let e = power::input(device);
            let dir = if e >> 31 == 0 {
                if org.panel != Panel::Books && e as u8 != b'q' {
                    if matches!(e as u8, b'h' | b'l') {
                        org.panel = Panel::Books;
                        break;
                    }
                    continue;
                }
                match e as u8 {
                    b'q' => return None,
                    b'h' | b'l' => return Some((active, Home)),
                    b'n' => 1,
                    b'p' => -1,
                    b's' => {
                        view.az = !view.az;
                        start = 0;
                        break;
                    }
                    b'a' | b'r' | b'u' => {
                        view.filter = match e as u8 {
                            b'r' => Filter::Reading,
                            b'u' => Filter::Unread,
                            _ => Filter::All,
                        };
                        start = 0;
                        break;
                    }
                    k @ b'1'..=b'4' if start + usize::from(k - b'1') < n => {
                        return Some((ids[start + usize::from(k - b'1')], Home));
                    }
                    _ => continue,
                }
            } else {
                let (x, y) = ((e & 4095) as usize, ((e >> 12) & 4095) as usize);
                match (e >> 24) & 3 {
                    0 => {
                        press = Some((x, y));
                        continue;
                    }
                    1 => {
                        let Some((sx, sy)) = press.take() else {
                            continue;
                        };
                        if org.panel != Panel::Books {
                            if x.abs_diff(sx) > 48 || y.abs_diff(sy) > 48 {
                                continue;
                            }
                            org.tap(device, shelf, view, x, y);
                            if org.panel == Panel::Books && org.scope != Scope::Library {
                                start = 0;
                            }
                            break;
                        }
                        if x.abs_diff(sx) > 128 && x.abs_diff(sx) > y.abs_diff(sy) {
                            if x < sx { 1 } else { -1 }
                        } else if x.abs_diff(sx) > 48 || y.abs_diff(sy) > 48 {
                            continue;
                        } else if y < 140 && x > 900 {
                            if org.scope == Scope::History {
                                continue;
                            }
                            view.az = !view.az;
                            start = 0;
                            break;
                        } else if y < 140 && x < 370 {
                            return Some((active, Home));
                        } else if y < 140 {
                            org.search(x);
                            start = 0;
                            break;
                        } else if (304..TOP).contains(&y) && org.scope != Scope::History {
                            view.filter = [Filter::All, Filter::Reading, Filter::Unread]
                                [(x.saturating_sub(72) / 376).min(2)];
                            start = 0;
                            break;
                        } else if n == 0 && (1010..1190).contains(&y) && (405..865).contains(&x) {
                            org.reset(view);
                            start = 0;
                            break;
                        } else if y >= 1500 {
                            if (168..1100).contains(&x) {
                                org.tab_tap(view, x);
                                start = 0;
                                break;
                            }
                            if x > 636 { 1 } else { -1 }
                        } else if (TOP..TOP + ROWS_PER_PAGE * ROW).contains(&y)
                            && start + (y - TOP) / ROW < n
                        {
                            let picked = ids[start + (y - TOP) / ROW];
                            if x >= 1076 {
                                org.row_tap(device, shelf, picked, (y - TOP) % ROW);
                                break;
                            }
                            let target = if cfg!(feature = "ko-service") {
                                Read
                            } else {
                                Home
                            };
                            return Some((picked, target));
                        } else {
                            continue;
                        }
                    }
                    2 => continue,
                    _ => {
                        press = None;
                        continue;
                    }
                }
            };
            if dir < 0 {
                start = start.saturating_sub(ROWS_PER_PAGE);
            } else if start + ROWS_PER_PAGE < n {
                start += ROWS_PER_PAGE;
            }
            break;
        }
    }
}

pub(super) enum Fault {
    Volume,
    Shelf,
    Book,
    Record,
}

pub(super) fn retry(device: &mut Reader, fault: Fault) -> bool {
    let (code, title) = match fault {
        Fault::Volume => ("volume", "Storage unavailable"),
        Fault::Shelf => ("shelf", "Couldn’t load the library"),
        Fault::Book => ("book", "Couldn’t open this book"),
        Fault::Record => ("record", "Couldn’t read this page"),
    };
    // SAFETY: the previous display submission has completed. Failed
    // renders never submit a frame or emit a position checkpoint.
    let mut ink = Ink(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
    ink.0.fill(PAPER);
    ink.book(636, 636, 65, BLACK);
    ink.center(636, 794, HEAD, title, BLACK);
    ink.center(
        636,
        869,
        LABEL,
        "Try again or quit and reopen your library.",
        GRAY,
    );
    ink.pill(313, 958, 300, 96, 235);
    ink.center(463, 1019, BOLD, "Quit", BLACK);
    ink.pill(659, 958, 300, 96, BLACK);
    ink.center(809, 1019, BOLD, "Retry", PAPER);
    device.accept(0);
    device.complete();
    #[cfg(feature = "ram-shelf")]
    let _ = writeln!(device, "ERROR RAM {code}");
    #[cfg(not(feature = "ram-shelf"))]
    let _ = writeln!(device, "ERROR eMMC {code}");
    let mut pressed = None;
    loop {
        let e = power::input(device);
        if e == b'q' as u32 {
            return false;
        }
        if e == b'r' as u32 {
            return true;
        }
        if e >> 31 == 0 {
            continue;
        }
        let (x, y) = (e & 4095, (e >> 12) & 4095);
        let button = if !(958..1054).contains(&y) {
            None
        } else if (313..613).contains(&x) {
            Some(false)
        } else if (659..959).contains(&x) {
            Some(true)
        } else {
            None
        };
        match (e >> 24) & 3 {
            0 => pressed = button,
            1 => {
                if pressed.take() == button
                    && let Some(answer) = button
                {
                    return answer;
                }
            }
            2 => (),
            _ => pressed = None,
        }
    }
}

fn read_index(disk: &Book, index: &mut Record) -> Option<usize> {
    disk.record(1, index)?;
    let count = num(index, 8);
    if &index[..8] != b"INKSHLF2"
        || !(1..=32).contains(&count)
        || num(index, 10) != 1
        || num(index, 10 + 2 * count) != disk.pages as usize
    {
        return None;
    }
    let mut seen = 0u32;
    for i in 0..count {
        let id = index[12 + 2 * count + i] as usize;
        if num(index, 10 + 2 * i) >= num(index, 12 + 2 * i) || id >= count || seen & (1 << id) != 0
        {
            return None;
        }
        seen |= 1 << id;
    }
    Some(count)
}

pub(super) fn run(device: &mut Reader, disk: &Book) {
    let mut index = [0; 8192];
    let count = loop {
        if let Some(count) = read_index(disk, &mut index) {
            break count;
        }
        if !retry(device, Fault::Shelf) {
            return;
        }
    };
    let mut states = [State::new(); 32];
    // The original and appended indexes have independent storage. A failed
    // mount cannot disturb the active index, even during its final check.
    #[cfg(feature = "bellatrix-usb")]
    let appended = core::cell::OnceCell::new();
    let mut shelf = Shelf {
        disk,
        index: &index,
        count,
        recent: core::array::from_fn(|i| i),
        persistent: false,
        #[cfg(feature = "ram-shelf")]
        journals: [const { None }; 32],
        #[cfg(feature = "ram-shelf")]
        sequence: Cell::new(None),
        #[cfg(feature = "bellatrix-usb")]
        transfer: if count == 32 {
            Transfer::Full
        } else {
            Transfer::Ready
        },
    };
    let mut view = View {
        filter: Filter::All,
        az: false,
    };
    shelf.restore(&mut states[..count], &mut view);
    #[cfg(feature = "ram-shelf")]
    shelf.restore_journals(device, &mut states[..count]);
    let mut org = Organizer::new(&shelf);
    let mut active = shelf.recent[0];
    // Prepare the featured book while Home is visible. No opening event,
    // recent-list change, or profile write until the user chooses to read.
    #[cfg(feature = "ko-service")]
    warm(&states[active], active);
    loop {
        let Some(volume) = shelf.book(active) else {
            return;
        };
        let mut current = states[active];
        let count = shelf.count;
        let action = read_book(
            device,
            &volume,
            &mut current,
            active,
            &mut shelf,
            &mut states[..count],
        );
        states[active] = current;
        let (next, screen) = match action {
            Action::Quit => return,
            #[cfg(feature = "bellatrix-usb")]
            Action::Import(attachment) => {
                let _ = writeln!(device, "USB receiving books={}", shelf.count);
                let incoming = appended.get_or_init(|| {
                    let disk = Book::receive_append(attachment)?;
                    let mut index = [0; 8192];
                    let total = read_index(&disk, &mut index)?;
                    (total > shelf.count).then_some((disk, index, total))
                });
                if let Some((disk, index, total)) = incoming {
                    // The driver checked the whole original prefix. All old
                    // IDs, bookmarks and journal counters remain valid. The
                    // unused suffix of recent and states is already fresh.
                    let added = *total - shelf.count;
                    shelf.disk = disk;
                    shelf.index = index;
                    shelf.count = *total;
                    shelf.transfer = Transfer::Added(added);
                    org.refresh_search(&shelf);
                    let _ = writeln!(device, "USB added books={added} total={total}");
                } else {
                    shelf.transfer = Transfer::Failed;
                    let _ = writeln!(device, "USB transfer failed books={}", shelf.count);
                }
                continue;
            }
            Action::InvalidBook => {
                if !retry(device, Fault::Book) {
                    return;
                }
                continue;
            }
            Action::Browse => {
                let Some(selection) = browse(
                    device,
                    &shelf,
                    &states[..count],
                    active,
                    &mut view,
                    &mut org,
                ) else {
                    return;
                };
                selection
            }
            Action::ReadBook(id) => (id, Read),
        };
        // The journal keeps a separate night preference per edition.
        if !matches!(
            &shelf.index[128..137],
            b"ZEROPAIRS" | b"ZEROACK01" | b"ZERORAMJ1" | b"ZERONVM01"
        ) {
            states[next].dark = states[active].dark;
        }
        #[cfg(feature = "ko-service")]
        if screen == Read {
            let mut header = [0; 8192];
            if shelf
                .book(next)
                .and_then(|book| book.record(1, &mut header))
                .is_none()
            {
                return;
            }
            let (title, _) = fields(&header[18..]);
            if states[next].open_ko(device, next, title, &shelf, false) {
                return;
            }
        } else {
            states[next].go(screen);
        }
        #[cfg(not(feature = "ko-service"))]
        states[next].go(screen);
        shelf.promote(next);
        active = next;
    }
}
