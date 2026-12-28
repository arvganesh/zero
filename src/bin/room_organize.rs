//! Local shelf organization. Search inspects each volume's metadata only when
//! submitted. Ordinary page turns and keystrokes never rescan the shelf.
use super::*;

const FAVORITE: u16 = 1 << 8;
const KEYS: [&[u8]; 4] = [b"1234567890", b"qwertyuiop", b"asdfghjkl", b"zxcvbnm"];
const TABS: [(i32, &str); 4] = [
    (270, "Library"),
    (492, "Favorites"),
    (760, "Collections"),
    (1010, "History"),
];

#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) enum Scope {
    Library,
    Favorites,
    Collection(usize),
    History,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) enum Panel {
    Books,
    Collections,
    Search,
    Name(usize),
    Delete(usize),
}

#[derive(Default, Copy, Clone)]
struct Text([u8; 24]);

impl Text {
    fn get(&self) -> &str {
        fields(&self.0).0
    }
    fn key(&mut self, mut k: u8, name: bool) {
        let n = self.get().len();
        if n == self.0.len() || (k == b' ' && (n == 0 || self.0[n - 1] == b' ')) {
            return;
        }
        if n == 0 && name {
            k = k.to_ascii_uppercase();
        }
        self.0[n] = k;
    }
    fn erase(&mut self) {
        let n = self.get().len();
        if n > 0 {
            self.0[n - 1] = 0;
        }
    }
}

pub(super) struct Organizer {
    names: [Text; 8],
    flags: [u16; 32],
    selection: Option<usize>,
    draft: Text,
    query: Text,
    matches: u32,
    pub scope: Scope,
    pub panel: Panel,
}

impl Organizer {
    pub fn new(shelf: &Shelf) -> Self {
        let mut result = Self {
            names: [Text::default(); 8],
            flags: [0; 32],
            selection: None,
            draft: Text::default(),
            query: Text::default(),
            matches: u32::MAX,
            scope: Scope::Library,
            panel: Panel::Books,
        };
        let b = &shelf.index[256..];
        if shelf.persistent && &b[..8] == b"ZEROLIB1" {
            for (i, name) in result.names.iter_mut().enumerate() {
                let bytes = &b[8 + i * 24..8 + (i + 1) * 24];
                if bytes
                    .iter()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b' ' | 0))
                {
                    name.0.copy_from_slice(bytes);
                }
            }
            for (i, flags) in result.flags.iter_mut().enumerate() {
                *flags = num(b, 200 + 2 * i) as u16;
            }
        }
        result
    }

    pub fn includes(&self, id: usize, reading: bool) -> bool {
        self.matches & (1 << id) != 0
            && match self.scope {
                Scope::Library => true,
                Scope::Favorites => self.flags[id] & FAVORITE != 0,
                Scope::Collection(i) => self.flags[id] & (1 << i) != 0,
                Scope::History => reading,
            }
    }

    pub fn title(&self) -> &str {
        match self.scope {
            Scope::Library => "Library",
            Scope::Favorites => "Favorites",
            Scope::Collection(i) => self.names[i].get(),
            Scope::History => "History",
        }
    }

    pub fn empty(&self, filter: Filter) -> (&str, &str) {
        if !self.query.get().is_empty() {
            return ("No matching books", "Clear search");
        }
        if self.scope != Scope::History {
            match filter {
                Filter::Reading => return ("No books started yet", "Show all books"),
                Filter::Unread => return ("No unread books", "Show all books"),
                _ => {}
            }
        }
        let msg = match self.scope {
            Scope::Favorites => "Tap a star to save a favorite",
            Scope::Collection(_) => "Tap ••• on a book to add it here",
            _ => "No books started yet",
        };
        (msg, "Show all books")
    }

    pub fn reset(&mut self, view: &mut View) {
        if self.query.get().is_empty() {
            self.scope = Scope::Library;
            view.filter = Filter::All;
        }
        self.query = Text::default();
        self.matches = u32::MAX;
    }

    pub fn search_button(&self, ink: &mut Ink) {
        ink.pill(383, 20, 506, 96, 238);
        ink.dot(439, 62, 18, BLACK);
        ink.dot(439, 62, 14, 238);
        ink.line(453, 76, 468, 91, 2, BLACK);
        if self.query.get().is_empty() {
            ink.text(494, 80, LABEL, "Title or author", GRAY);
        } else {
            ink.fit(494, 80, LABEL, self.query.get(), 298, BLACK);
            ink.line(818, 54, 846, 82, 2, BLACK);
            ink.line(846, 54, 818, 82, 2, BLACK);
        }
    }

    pub fn search(&mut self, x: usize) {
        if x >= 800 && !self.query.get().is_empty() {
            self.query = Text::default();
            self.matches = u32::MAX;
        } else {
            self.panel = Panel::Search;
            self.draft = self.query;
        }
    }

    fn submit_search(&mut self, shelf: &Shelf) {
        self.query = self.draft;
        self.panel = Panel::Books;
        self.refresh_search(shelf);
    }

    pub(super) fn refresh_search(&mut self, shelf: &Shelf) {
        let query = self.query.get().trim().as_bytes();
        if query.is_empty() {
            self.matches = u32::MAX;
            return;
        }
        self.matches = 0;
        let mut header = [0; 8192];
        for id in 0..shelf.count {
            if shelf
                .book(id)
                .and_then(|b| b.record(1, &mut header))
                .is_some()
            {
                let (title, author) = if &header[1536..1544] == b"ZEROFIND" {
                    fields(&header[1544..2048])
                } else {
                    fields(&header[18..])
                };
                if [title, author].iter().any(|s| {
                    s.as_bytes()
                        .windows(query.len())
                        .any(|w| w.eq_ignore_ascii_case(query))
                }) {
                    self.matches |= 1 << id;
                }
            }
        }
    }

    pub fn row(&self, ink: &mut Ink, id: usize, y: i32) {
        let star = [
            (0, -31),
            (9, -10),
            (32, -9),
            (14, 6),
            (20, 29),
            (0, 16),
            (-20, 29),
            (-14, 6),
            (-32, -9),
            (-9, -10),
            (0, -31),
        ];
        let on = self.flags[id] & FAVORITE != 0;
        for edge in star.windows(2) {
            let (a, b) = (edge[0], edge[1]);
            for i in 0..if on { 32 } else { 1 } {
                let scale = 32 - i;
                ink.line(
                    1155 + a.0 * scale / 32,
                    y + 74 + a.1 * scale / 32,
                    1155 + b.0 * scale / 32,
                    y + 74 + b.1 * scale / 32,
                    2,
                    if on { BLACK } else { GRAY },
                );
            }
        }
        for x in [1130, 1155, 1180] {
            ink.dot(x, y + 186, 6, BLACK);
        }
    }

    fn toggle(&mut self, device: &mut Reader, shelf: &Shelf, id: usize, mask: u16) {
        self.flags[id] ^= mask;
        if shelf.persistent {
            let _ = writeln!(device, "ZEROLIB1 book {id} {}", self.flags[id]);
        }
    }

    pub fn row_tap(&mut self, device: &mut Reader, shelf: &Shelf, id: usize, y: usize) {
        if y < ROW / 2 {
            self.toggle(device, shelf, id, FAVORITE);
        } else {
            self.panel = Panel::Collections;
            self.selection = Some(id);
        }
    }

    pub fn tabs(&self, ink: &mut Ink) {
        let selected = match self.scope {
            Scope::Library => 0,
            Scope::Favorites => 1,
            Scope::Collection(_) => 2,
            Scope::History => 3,
        };
        for (i, (x, name)) in TABS.iter().enumerate() {
            if selected == i {
                ink.center(*x, 1607, BOLD, name, BLACK);
                ink.rect(*x - 69, 1631, 138, 5, BLACK);
            } else {
                ink.center(*x, 1607, LABEL, name, GRAY);
            }
        }
    }

    pub fn tab_tap(&mut self, view: &mut View, x: usize) {
        if (618..890).contains(&x) {
            self.panel = Panel::Collections;
            self.selection = None;
            return;
        }
        self.reset(view);
        view.filter = Filter::All;
        self.scope = if x < 380 {
            Scope::Library
        } else if x < 618 {
            Scope::Favorites
        } else {
            Scope::History
        };
    }

    pub fn draw(&self, ink: &mut Ink, shelf: &Shelf) {
        ink.0.fill(PAPER);
        ink.arrow(89, 68, -1, BLACK);
        ink.text(
            144,
            80,
            BOLD,
            if self.panel == Panel::Collections {
                "Done"
            } else {
                "Cancel"
            },
            BLACK,
        );
        ink.rect(0, 137, 1272, 2, BLACK);
        match self.panel {
            Panel::Collections => self.collections(ink, shelf),
            Panel::Search | Panel::Name(_) => self.editor(ink),
            Panel::Delete(i) => {
                ink.center(636, 566, HEAD, "Delete collection?", BLACK);
                ink.fit(90, 702, LOGO, self.names[i].get(), 1090, BLACK);
                ink.center(
                    636,
                    840,
                    LABEL,
                    "All books and reading progress will stay in your library.",
                    GRAY,
                );
                ink.pill(406, 970, 460, 112, BLACK);
                ink.center(636, 1039, BOLD, "Delete collection", PAPER);
            }
            Panel::Books => unreachable!(),
        }
    }

    fn slots(&self) -> impl Iterator<Item = usize> + '_ {
        (0..8).filter(|&i| !self.names[i].get().is_empty())
    }

    fn collections(&self, ink: &mut Ink, shelf: &Shelf) {
        ink.text(72, 268, HERO, "Collections", BLACK);
        if let Some(id) = self.selection {
            let mut header = [0; 8192];
            if shelf
                .book(id)
                .and_then(|b| b.record(1, &mut header))
                .is_some()
            {
                ink.fit(76, 354, BOLD, fields(&header[18..]).0, 1110, GRAY);
            }
        } else {
            ink.text(
                76,
                354,
                LABEL,
                "Use ••• beside any book to add it to a collection.",
                GRAY,
            );
        }
        let n = self.slots().count();
        if n < 8 {
            ink.pill(838, 179, 362, 104, BLACK);
            ink.center(1019, 245, BOLD, "+ New collection", PAPER);
        }
        if n == 0 {
            ink.book(636, 782, 72, GRAY);
            ink.center(636, 942, HEAD, "No collections yet", BLACK);
            ink.center(
                636,
                1025,
                LABEL,
                "Create a collection to group books together.",
                GRAY,
            );
        }
        for (row, slot) in self.slots().enumerate() {
            let y = 420 + 144 * row as i32;
            let bit = 1 << slot;
            let count = self.flags[..shelf.count]
                .iter()
                .filter(|&&f| f & bit != 0)
                .count();
            ink.rect(72, y, 1128, 2, RULE);
            ink.fit(80, y + 88, LOGO, self.names[slot].get(), 754, BLACK);
            let count = label!("{} {}", count, if count == 1 { "book" } else { "books" });
            ink.center(950, y + 84, LABEL, count.text(), GRAY);
            if let Some(id) = self.selection {
                ink.dot(1140, y + 72, 28, BLACK);
                if self.flags[id] & bit == 0 {
                    ink.dot(1140, y + 72, 25, PAPER);
                } else {
                    ink.line(1126, y + 72, 1137, y + 82, 2, PAPER);
                    ink.line(1137, y + 82, 1155, y + 61, 2, PAPER);
                }
            } else {
                ink.center(1140, y + 84, BOLD, "Edit", BLACK);
            }
        }
    }

    fn duplicate(&self, slot: usize) -> bool {
        self.slots().any(|i| {
            i != slot
                && self.names[i]
                    .get()
                    .eq_ignore_ascii_case(self.draft.get().trim())
        })
    }

    fn editor(&self, ink: &mut Ink) {
        let editing = if let Panel::Name(i) = self.panel {
            Some(i)
        } else {
            None
        };
        let title = match editing {
            None => "Search",
            Some(i) if self.names[i].get().is_empty() => "New collection",
            Some(_) => {
                ink.text(1078, 80, BOLD, "Delete", BLACK);
                "Rename collection"
            }
        };
        ink.text(72, 280, HEAD, title, BLACK);
        ink.text(
            76,
            423,
            LABEL,
            if editing.is_some() {
                "Collection name"
            } else {
                "Title or author"
            },
            GRAY,
        );
        ink.fit(76, 534, LOGO, self.draft.get(), 1100, BLACK);
        let pen = (80 + width(LOGO, self.draft.get())).min(1180);
        ink.rect(pen, 489, 3, 55, BLACK);
        ink.rect(72, 574, 1128, 3, BLACK);
        if let Some(i) = editing
            && self.duplicate(i)
        {
            ink.text(
                76,
                650,
                LABEL,
                "That collection name is already in use.",
                BLACK,
            );
        }
        ink.text(
            1100,
            650,
            SMALL,
            label!("{}/24", self.draft.get().len()).text(),
            GRAY,
        );
        for (r, keys) in KEYS.iter().enumerate() {
            let y = 801 + r as i32 * 134;
            let left = 636 - 60 * keys.len() as i32;
            for (c, key) in keys.iter().enumerate() {
                let x = left + c as i32 * 120;
                ink.rect(x + 5, y, 110, 122, 233);
                ink.center(
                    x + 60,
                    y + 74,
                    BOLD,
                    label!("{}", key.to_ascii_uppercase() as char).text(),
                    BLACK,
                );
            }
        }
        for (x, w, key) in [
            (41, 264, "Clear"),
            (315, 640, "Space"),
            (965, 266, "Backspace"),
        ] {
            ink.rect(x, 1337, w, 122, 233);
            ink.center(x + w / 2, 1411, BOLD, key, BLACK);
        }
        let disabled =
            editing.is_some_and(|i| self.draft.get().trim().is_empty() || self.duplicate(i));
        ink.pill(353, 1512, 566, 112, if disabled { RULE } else { BLACK });
        ink.center(
            636,
            1581,
            BOLD,
            if editing.is_some() { "Save" } else { "Search" },
            PAPER,
        );
    }

    fn set_name(&mut self, device: &mut Reader, shelf: &Shelf, slot: usize, name: Text) {
        self.names[slot] = name;
        if shelf.persistent {
            let text = if name.get().is_empty() {
                "-"
            } else {
                name.get()
            };
            let _ = writeln!(device, "ZEROLIB1 name {slot} {text}");
        }
        self.panel = Panel::Collections;
    }

    pub fn tap(&mut self, device: &mut Reader, shelf: &Shelf, view: &mut View, x: usize, y: usize) {
        if x < 380 && y < 140 {
            self.panel = match self.panel {
                Panel::Delete(i) => Panel::Name(i),
                Panel::Name(_) => Panel::Collections,
                _ => Panel::Books,
            };
            return;
        }
        match self.panel {
            Panel::Collections => {
                if x >= 830 && (160..310).contains(&y) {
                    if let Some(slot) = self.names.iter().position(|s| s.get().is_empty()) {
                        self.draft = Text::default();
                        self.panel = Panel::Name(slot);
                    }
                } else if y >= 420 {
                    let slot = self.slots().nth((y - 420) / 144);
                    if let Some(i) = slot {
                        if let Some(id) = self.selection {
                            self.toggle(device, shelf, id, 1 << i);
                        } else if x >= 1050 {
                            self.draft = self.names[i];
                            self.panel = Panel::Name(i);
                        } else {
                            self.scope = Scope::Collection(i);
                            self.query = Text::default();
                            self.matches = u32::MAX;
                            view.filter = Filter::All;
                            self.panel = Panel::Books;
                        }
                    }
                }
            }
            Panel::Delete(i) => {
                if (400..872).contains(&x) && (956..1096).contains(&y) {
                    self.set_name(device, shelf, i, Text::default());
                    for flags in &mut self.flags {
                        *flags &= !(1 << i);
                    }
                    if self.scope == Scope::Collection(i) {
                        self.scope = Scope::Library;
                    }
                }
            }
            Panel::Name(_) | Panel::Search => {
                let naming = self.panel != Panel::Search;
                if let Panel::Name(i) = self.panel
                    && x >= 1000
                    && y < 140
                    && !self.names[i].get().is_empty()
                {
                    self.panel = Panel::Delete(i);
                } else if (801..1337).contains(&y) {
                    let keys = KEYS[(y - 801) / 134];
                    let left = 636 - keys.len() * 60;
                    if x >= left
                        && let Some(&key) = keys.get((x - left) / 120)
                    {
                        self.draft.key(key, naming);
                    }
                } else if (1337..1470).contains(&y) {
                    if x < 310 {
                        self.draft = Text::default();
                    } else if x < 960 {
                        self.draft.key(b' ', naming);
                    } else {
                        self.draft.erase();
                    }
                } else if (1500..1640).contains(&y) && (340..930).contains(&x) {
                    if let Panel::Name(i) = self.panel {
                        if self.draft.get().ends_with(' ') {
                            self.draft.erase();
                        }
                        if !self.draft.get().is_empty() && !self.duplicate(i) {
                            self.set_name(device, shelf, i, self.draft);
                            if let Some(id) = self.selection {
                                self.toggle(device, shelf, id, 1 << i);
                            }
                        }
                    } else {
                        self.submit_search(shelf);
                    }
                }
            }
            Panel::Books => unreachable!(),
        }
    }
}
