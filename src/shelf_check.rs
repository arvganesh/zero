//! Validate the native room format before accepting a complete USB import.
//! All offsets refer to the received byte count, never unused staging RAM.
const SIZE: usize = 8192;
const COVER: usize = 8;
type Record = [u8; SIZE];

fn num(record: &Record, at: usize) -> usize {
    usize::from(u16::from_le_bytes([record[at], record[at + 1]]))
}

fn fields(bytes: &[u8]) -> Option<(&str, &str, &[u8])> {
    let mut fields = bytes.splitn(3, |&x| x == 0);
    Some((
        core::str::from_utf8(fields.next()?).ok()?,
        core::str::from_utf8(fields.next()?).ok()?,
        fields.next()?,
    ))
}

// The private wire carries content only. A transferred catalog must never
// opt into the reader's saved state or acknowledgement protocols.
fn unused(bytes: &[u8]) -> bool {
    bytes.iter().all(|&b| b == 0 || b == b' ')
}

fn search_key(label: &str, key: &str) -> bool {
    // room.library_metadata truncates *after* stripping, so the last byte
    // may be a space at the limit. Entirely non-Latin keys may be empty.
    if key.len() > 250
        || key.starts_with(' ')
        || (key.len() < 250 && key.ends_with(' '))
        || key.contains("  ")
        || !key
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b' ')
    {
        return false;
    }
    // Outside ASCII the packer applies Unicode casefold + NFKD. We can
    // check that key's wire format here without shipping Unicode tables.
    if !label.is_ascii() {
        return true;
    }
    let mut separator = false;
    let mut started = false;
    let mut bytes = key.bytes();
    for b in label.bytes() {
        if b.is_ascii_alphanumeric() {
            if (separator && bytes.next() != Some(b' '))
                || bytes.next() != Some(b.to_ascii_lowercase())
            {
                return false;
            }
            started = true;
            separator = false;
        } else if b != b'\'' {
            separator = started;
        }
    }
    bytes.next().is_none()
}

fn metadata(h: &Record) -> bool {
    let Some((title, author, pad)) = fields(&h[18..1536]) else {
        return false;
    };
    let Some((title_key, author_key, tail)) = fields(&h[1544..2048]) else {
        return false;
    };
    !title.is_empty()
        && title.chars().count() <= 200
        && author.chars().count() <= 160
        && pad.iter().all(|&b| b == 0)
        && &h[1536..1544] == b"ZEROFIND"
        && search_key(title, title_key)
        && search_key(author, author_key)
        && unused(tail)
        && unused(&h[2048..SIZE - 1])
}

fn anchor(row: &Record) -> [usize; 3] {
    [num(row, 0), num(row, 2), num(row, 4)]
}

// room.prepare uses bisect_right on three lists of page starts. Merge the
// three views back into source order. At each distinct start every new page
// has exactly the same triple, and only those views advance by one. This also
// validates the reciprocal links between layouts, even inside long chapters.
fn layouts(chapters: &[Record], mut notes: &[Record], pages: [&[Record]; 3]) -> bool {
    let mut last = [0; 3];
    let mut chapter = 0;
    while let Some(next) = (0..3)
        .filter_map(|i| pages[i].get(last[i]).map(anchor))
        .min()
    {
        if next == last {
            return false;
        }
        // Every chapter starts on a fresh page in *all* layouts, including
        // empty spine items. Only a chapter boundary may change its index.
        if chapters.get(chapter).map(anchor) == Some(next) {
            if (0..3).any(|i| next[i] != last[i] + 1) {
                return false;
            }
            chapter += 1;
        }
        for i in 0..3 {
            if next[i] == last[i] {
                continue;
            }
            let Some(row) = pages[i].get(last[i]) else {
                return false;
            };
            if next[i] != last[i] + 1 || anchor(row) != next || num(row, 6) + 1 != chapter {
                return false;
            }
        }
        // Several excerpts can be on the same page. Each anchor must be
        // reachable in source order. A note can never straddle two chapters
        // in its three page references.
        while notes.first().map(anchor) == Some(next) {
            notes = &notes[1..];
        }
        last = next;
    }
    chapter == chapters.len() && notes.is_empty()
}

fn edition(rows: &[Record]) -> bool {
    let Some(h) = rows.first() else { return false };
    let chapters = num(h, 8);
    let notes = num(h, 10);
    let counts = [num(h, 12), num(h, 14), num(h, 16)];
    // All lengths are 16-bit. Even the sum fits ARM32 usize.
    if &h[..8] != b"INKROOM1"
        || !metadata(h)
        || !(1..=1024).contains(&chapters)
        || notes > 512
        || counts.iter().any(|&n| n < chapters)
        || rows.len() != 1 + chapters + notes + counts.iter().sum::<usize>() + COVER
        || rows[rows.len() - COVER..]
            .iter()
            .any(|r| !unused(&r[6912..SIZE - 1]))
    {
        return false;
    }
    let entries = &rows[1..rows.len() - COVER];
    for (i, row) in entries.iter().enumerate() {
        let Some((body, extra, pad)) = fields(&row[8..SIZE - 1]) else {
            return false;
        };
        if !unused(pad) {
            return false;
        }
        if i < chapters {
            if num(row, 6) != i || !extra.is_empty() || body.chars().count() > 80 {
                return false;
            }
        } else if i < chapters + notes {
            if num(row, 6) != 0
                || body.is_empty()
                || body.chars().count() > 800
                || extra.chars().count() > 800
            {
                return false;
            }
        } else if !extra.is_empty() {
            return false;
        }
    }
    let (chapters, rest) = entries.split_at(chapters);
    let (notes, rest) = rest.split_at(notes);
    let (small, rest) = rest.split_at(counts[0]);
    let (medium, large) = rest.split_at(counts[1]);
    layouts(chapters, notes, [small, medium, large])
}

fn index(payload: &[u8]) -> Option<&[Record]> {
    let (rows, rem) = payload.as_chunks::<SIZE>();
    let head = rows.first()?;
    let count = num(head, 8);
    if !rem.is_empty()
        || rows.len() > 16384
        || &head[..8] != b"INKSHLF2"
        || !(1..=32).contains(&count)
        || !unused(&head[12 + count * 3..SIZE - 1])
        || num(head, 10) != 1
        || num(head, 10 + count * 2) != rows.len()
        || rows.iter().any(|r| r[SIZE - 1] != 12)
    {
        return None;
    }
    let mut seen = 0u32;
    for i in 0..count {
        let id = head[12 + count * 2 + i] as usize;
        if id >= count || seen & (1 << id) != 0 || num(head, 10 + i * 2) >= num(head, 12 + i * 2) {
            return None;
        }
        seen |= 1 << id;
    }
    Some(rows)
}

// index() has established strictly increasing boundaries ending at rows.len().
fn volume(rows: &[Record], i: usize) -> &[Record] {
    &rows[num(&rows[0], 10 + 2 * i)..num(&rows[0], 12 + 2 * i)]
}

/// Validate every volume, including books the reader has not yet opened.
pub fn valid(payload: &[u8]) -> bool {
    index(payload).is_some_and(|rows| (0..num(&rows[0], 8)).all(|i| edition(volume(rows, i))))
}

/// Only append new editions to a live shelf. Both arguments contain complete
/// record payloads without RAM headers. The title permutation can legitimately
/// change, but the original boundaries and every byte of the books must stay.
pub fn extends(current: &[u8], candidate: &[u8]) -> bool {
    let (Some(old), Some(new)) = (index(current), index(candidate)) else {
        return false;
    };
    let before = num(&old[0], 8);
    let after = num(&new[0], 8);
    let end = 12 + 2 * before;
    if after <= before
        || candidate.len() <= current.len()
        || old[0][10..end] != new[0][10..end]
        || current[SIZE..] != candidate[SIZE..current.len()]
    {
        return false;
    }
    // The shared prefix is byte-identical, so one pass through the new
    // volumes validates both shelves. Existing duplicates may stay in place.
    for i in 0..after {
        let book = volume(new, i);
        if !edition(book)
            || (i >= before && (0..i).any(|j| book.as_flattened() == volume(new, j).as_flattened()))
        {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    extern crate std;

    fn fixture() -> std::vec::Vec<Record> {
        let mut rows = std::vec![[0u8; SIZE]; 35];
        for row in &mut rows {
            row[SIZE - 1] = 12;
        }
        rows[0][..8].copy_from_slice(b"INKSHLF2");
        rows[0][8..18].copy_from_slice(&[2, 0, 1, 0, 18, 0, 35, 0, 1, 0]);
        for start in [1, 18] {
            let h = &mut rows[start];
            h[..8].copy_from_slice(b"INKROOM1");
            h[8..19].copy_from_slice(&[2, 0, 0, 0, 2, 0, 2, 0, 2, 0, b'A']);
            if start == 1 {
                h[18] = b'B';
            }
            h[1536..1544].copy_from_slice(b"ZEROFIND");
            h[1544] = h[18].to_ascii_lowercase();
            for j in 0..8 {
                let n = (j % 2) as u8;
                rows[start + j + 1][..8].copy_from_slice(&[n + 1, 0, n + 1, 0, n + 1, 0, n, 0]);
            }
        }
        rows
    }
    #[test]
    fn cover_pixels_are_not_checksummed() {
        // Pairwise finding inkLab-pair-journal-shelf: shelf_check::valid() checks
        // structure only; cover rows (last COVER=8 records) are validated only
        // for unused bytes [6912..SIZE-1]. Arbitrary pixel/bit corruption in
        // the first 6912 bytes of a cover row still passes valid().
        let mut rows = fixture();
        assert!(valid(rows.as_flattened()));
        let last = rows.len() - 1;
        rows[last][100] = 0x55;
        rows[last - 1][0] = 0xAA;
        assert!(
            valid(rows.as_flattened()),
            "changed cover pixels/headers are not detected by shelf_check::valid"
        );
    }

    #[test]
    fn later_volumes_and_every_layout_are_checked() {
        let mut rows = fixture();
        assert!(valid(rows.as_flattened()));
        for (i, at, value) in [
            (0, 8, 33),
            (0, 128, b'Z'),
            (1, 2048, b'I'),
            (18, 4096, b'Z'),
            (0, 12, 255),
            (0, 17, 1),
            (18, 18, 0),
            (18, 19, 255),
            (18, 22, 1),
            (18, 1543, 0),
            (18, 1544, b'b'),
            (18, 1546, b'1'),
            (18, 2000, 1),
            (19, 9, b'A'),
            (22, 9, b'A'),
            (26, 100, b'A'),
            (27, 6912, 1),
            (19, 0, 2),
            (20, 4, 1),
            (22, 6, 0),
            (24, 6, 2),
            (26, 4, 3),
            (34, SIZE - 1, 0),
        ] {
            let saved = rows[i][at];
            rows[i][at] = value;
            assert!(!valid(rows.as_flattened()), "accepted row {i} at {at}");
            rows[i][at] = saved;
        }
        rows[26][8..SIZE - 1].fill(b'A');
        assert!(!valid(rows.as_flattened()));
    }
    #[test]
    fn never_scan_the_unused_tail() {
        let rows = fixture();
        let data = rows.as_flattened();
        for n in 0..rows.len() {
            assert!(!valid(&data[..n * SIZE]));
            assert!(!valid(&data[..n * SIZE + 1]));
        }
    }

    #[test]
    fn merge_shared_starts_notes_and_empty_chapters() {
        // Two empty chapters, with three additional page starts inside
        // the first. Starts #2 and #3 of the largest font are staggered.
        let mut rows = fixture();
        rows.truncate(18);
        rows.resize(24, [0; SIZE]);
        for row in &mut rows {
            row[SIZE - 1] = 12;
        }
        rows[0][8..18].copy_from_slice(&[1, 0, 1, 0, 24, 0, 0, 0, 0, 0]);
        rows[1][10..18].copy_from_slice(&[2, 0, 3, 0, 3, 0, 4, 0]);
        let first = [1, 1, 1, 0];
        let large = [1, 1, 2, 0];
        let two = [2, 2, 2, 0];
        let last = [2, 2, 3, 0];
        let second = [3, 3, 4, 1];
        let entries = [
            first, second, // chapter headings
            two, two, // repeated excerpts
            first, two, second, first, two, second, first, large, last, second,
        ];
        for (row, values) in rows[2..].iter_mut().zip(entries) {
            for (dst, value) in row[..8].iter_mut().step_by(2).zip(values) {
                *dst = value;
            }
        }
        rows[4][8..11].copy_from_slice(b"a\0b");
        rows[5][8] = b'c';
        assert!(valid(rows.as_flattened()));
        for (i, at, value) in [
            (3, 0, 2),  // inconsistent chapter boundary
            (4, 6, 1),  // unused excerpt chapter field
            (4, 8, 0),  // empty quote
            (4, 4, 3),  // earlier quote after the later quote
            (5, 0, 1),  // impossible combination, despite legal ranges
            (7, 0, 1),  // page's own index
            (7, 2, 3),  // contradictory reciprocal link
            (13, 0, 2), // jumps a simultaneous start
            (14, 4, 4), // missing a page
            (15, 6, 0), // last page in wrong chapter
        ] {
            let saved = rows[i][at];
            rows[i][at] = value;
            assert!(!valid(rows.as_flattened()), "accepted row {i} at {at}");
            rows[i][at] = saved;
        }
    }

    #[test]
    fn bounded_search_metadata() {
        assert!(search_key("It's...Book 2!", "its book 2"));
        assert!(search_key("東京", ""));
        assert!(search_key("L’été", "lete"));
        let mut key = "a".repeat(249);
        key.push(' ');
        assert!(search_key("ﬃ", &key));
        key.push('a');
        assert!(!search_key("ﬃ", &key));
        for key in ["a  b", " a", "a ", "A", "a\n", "à"] {
            assert!(!search_key("Ω", key));
        }
        let mut rows = fixture();
        let h = &mut rows[1];
        h[18..818].copy_from_slice("📚".repeat(200).as_bytes());
        h[1544] = 0;
        assert!(valid(rows.as_flattened()));
        rows[1][818] = b'A';
        assert!(!valid(rows.as_flattened()));
    }

    #[test]
    fn only_complete_distinct_additions_preserve_a_live_shelf() {
        let mut old = fixture();
        old.truncate(18);
        old[0][8..18].copy_from_slice(&[1, 0, 1, 0, 18, 0, 0, 0, 0, 0]);
        let mut new = fixture();
        let current = old.as_flattened();
        assert!(extends(current, new.as_flattened()));
        assert!(!extends(current, current));
        assert!(!extends(new.as_flattened(), current));
        assert!(!extends(&current[1..], new.as_flattened()));
        let mut bad = old.clone();
        bad[0][14] = 1; // invalid permutation only in the old index
        assert!(!extends(bad.as_flattened(), new.as_flattened()));
        bad[0][14] = 0;
        bad[1][1543] = 0;
        new[1][1543] = 0; // identical malformed old book on both sides
        assert!(!extends(bad.as_flattened(), new.as_flattened()));
        new[1][1543] = b'D';
        new[17][6911] = 1;
        assert!(valid(new.as_flattened()));
        assert!(!extends(current, new.as_flattened()));
        new[17][6911] = 0;
        new[0][12] = 19;
        assert!(!extends(current, new.as_flattened()));
        new[0][12] = 18;
        new[0][8..21].copy_from_slice(&[3, 0, 1, 0, 18, 0, 35, 0, 52, 0, 1, 2, 0]);
        new.extend_from_within(18..35);
        assert!(valid(new.as_flattened()));
        assert!(!extends(current, new.as_flattened())); // duplicates another addition
        new[51][6911] = 1;
        assert!(extends(current, new.as_flattened()));
        new.copy_within(1..18, 35);
        new[0][19..21].copy_from_slice(&[0, 2]);
        assert!(valid(new.as_flattened()));
        assert!(!extends(current, new.as_flattened())); // duplicates original
    }
}
