//! Optional native checkpoints for the simulator. All input comes through
//! ordinary book records. The host commits only complete UART lines.
use super::*;

const MAGIC: &[u8] = b"INKSAVE1";

fn restore_book(state: &mut State, header: &Record) {
    #[cfg(feature = "ko-service")]
    if &header[..8] == b"INKROOM1" && &header[3072..3079] == b"ZEROKO1" {
        let b = &header[3079..];
        let (p, total, font, n) = (num(b, 0), num(b, 2), b[4], num(b, 5));
        if (1..=total).contains(&p) && font >= 12 && n <= 256 && (n == 0 || b[7] == b'/') {
            state.ko.page = p as u32;
            state.ko.total = total as u32;
            state.ko.font = font as u32;
            state.ko.len = n;
            state.ko.anchor[..n].copy_from_slice(&b[7..7 + n]);
            state.last_ko = true;
        }
    }
    let b = &header[2048..];
    if &header[..8] != b"INKROOM1" || &b[..8] != MAGIC {
        return;
    }
    let pages = loc(&header[12..]);
    let page = num(b, 8);
    let size = b[10] as usize;
    let saved = b[12] as usize;
    if size >= pages.len()
        || !(1..=pages[size] as usize).contains(&page)
        || b[11] > 1
        || saved > MAX_MARKS
    {
        return;
    }
    for i in 0..saved {
        let anchor = loc(&b[13 + i * 6..]);
        if (0..3).any(|j| anchor[j] == 0 || anchor[j] > pages[j]) {
            return;
        }
        state.marks[i] = anchor;
    }
    state.p = page;
    state.size = size;
    state.opened = b[11] == 1;
    state.saved = saved;
}

impl Shelf<'_> {
    pub(super) fn restore(&mut self, states: &mut [State], view: &mut View) {
        let b = &self.index[128..];
        // The monitored journal and snapshot readers never use legacy
        // per-book UART checkpoints, including with an unexpected index.
        if cfg!(any(feature = "sim-live-journal", feature = "sim-read-only"))
            || &b[..8] != MAGIC
            || b[8] > 1
            || b[9] > 1
            || b[10] > 2
        {
            return;
        }
        let mut seen = 0u32;
        let ids = &b[11..11 + self.count];
        for &id in ids {
            if id as usize >= self.count || seen & (1 << id) != 0 {
                return;
            }
            seen |= 1 << id;
        }
        self.persistent = true;
        view.az = b[9] == 1;
        view.filter = [Filter::All, Filter::Reading, Filter::Unread][b[10] as usize];
        let mut header = [0; 8192];
        for (i, &id) in ids.iter().enumerate() {
            self.recent[i] = id as usize;
            states[i].dark = b[8] == 1;
            if let Some(book) = self.book(i)
                && book.record(1, &mut header).is_some()
            {
                restore_book(&mut states[i], &header);
            }
        }
    }

    pub(in super::super) fn checkpoint(&self, device: &mut Reader, id: usize, state: &State) {
        if !self.persistent {
            return;
        }
        let _ = write!(
            device,
            "INKSAVE1 {id} {} {} {} {} {}",
            state.p, state.size, state.opened as u8, state.dark as u8, state.saved
        );
        for [a, b, c] in &state.marks[..state.saved] {
            let _ = write!(device, " {a} {b} {c}");
        }
        let _ = writeln!(device);
    }

    pub(super) fn save_view(&self, device: &mut Reader, view: View) {
        if self.persistent {
            let _ = writeln!(device, "INKVIEW1 {} {}", view.az as u8, view.filter as u8);
        }
    }
}
