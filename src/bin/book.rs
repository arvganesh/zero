//! Read one pre-paginated file from the AO5 emulator's FAT32 volume.
//! This code runs in the reader task, with no access to the MSDC registers.
#[cfg(not(feature = "reading-room"))]
use super::FRAMES;
use super::msdc::sector;
#[cfg(not(feature = "reading-room"))]
use inklab::{SIZE, packed};

const BLOCKS: u32 = 16;
const PAGE: usize = BLOCKS as usize * 512;

fn le32(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes(b[at..at + 4].try_into().unwrap())
}

fn le16(b: &[u8], at: usize) -> u32 {
    u16::from_le_bytes(b[at..at + 2].try_into().unwrap()).into()
}

pub struct Book {
    first: u32,
    pub pages: u32,
}

impl Book {
    #[cfg(feature = "reading-room")]
    pub fn mount() -> Option<Self> {
        Self::open(super::msdc::sectors())
    }

    pub fn open(sectors: u32) -> Option<Self> {
        if sectors != super::msdc_pio::BOOK_SECTORS {
            return None;
        }
        let mbr = sector(0)?;
        if !mbr.starts_with(super::msdc_pio::BOOK_MARKER) {
            return None;
        }
        let start = le32(&mbr, 454);
        let size = le32(&mbr, 458);
        if mbr[510..] != [85, 170]
            || mbr[450] != 12
            || start == 0
            || size == 0
            || start.checked_add(size)? > sectors
        {
            return None;
        }
        let bpb = sector(start)?;
        let reserved = le16(&bpb, 14);
        let fat_size = le32(&bpb, 36);
        if bpb[510..] != [85, 170]
            || le16(&bpb, 11) != 512
            || bpb[13] != BLOCKS as u8
            || bpb[16] != 2
            || reserved == 0
            || le32(&bpb, 32) != size
            || le32(&bpb, 44) != 2
        {
            return None;
        }
        let overhead = reserved.checked_add(fat_size.checked_mul(2)?)?;
        let clusters = size.checked_sub(overhead)? / BLOCKS;
        if !(65525..0x0ffffff5).contains(&clusters) || fat_size.checked_mul(128)? < clusters + 2 {
            return None;
        }
        let data = start + overhead;
        let root = sector(data)?;
        let entry = root
            .chunks_exact(32)
            .take_while(|e| e[0] != 0)
            .find(|e| &e[..11] == b"BOOK    TXT" && e[11] & 0x18 == 0)?;
        let cluster = (le16(entry, 20) << 16) | le16(entry, 26);
        let bytes = le32(entry, 28);
        let pages = bytes / PAGE as u32;
        if cluster < 3
            || !(1..=16384).contains(&pages)
            || !bytes.is_multiple_of(PAGE as u32)
            || cluster.checked_add(pages)? > clusters + 2
        {
            return None;
        }

        // One page per cluster. Verify the complete contiguous chain before
        // allowing constant-time random access, including end-of-chain.
        let mut table = [0; 512];
        for i in cluster..cluster + pages {
            if i == cluster || i % 128 == 0 {
                table = sector(start + reserved + i / 128)?;
            }
            let next = le32(&table, (i as usize % 128) * 4) & 0x0fff_ffff;
            let last = i + 1 == cluster + pages;
            if (last && next < 0x0fff_fff8) || (!last && next != i + 1) {
                return None;
            }
        }
        Some(Self {
            first: data + (cluster - 2) * BLOCKS,
            pages,
        })
    }

    #[cfg(feature = "reading-room")]
    pub fn slice(&self, start: u32, end: u32) -> Option<Self> {
        if start >= end || end > self.pages {
            return None;
        }
        Some(Self {
            first: self.first + start * BLOCKS,
            pages: end - start,
        })
    }

    fn record_start(&self, page: u32) -> Option<u32> {
        if !(1..=self.pages).contains(&page) {
            return None;
        }
        Some(self.first + (page - 1) * BLOCKS)
    }

    /// For optional metadata only. The caller must validate the fields it
    /// uses because a prefix read cannot check the trailing record marker.
    #[cfg(feature = "reading-room")]
    pub fn record_prefix(&self, page: u32) -> Option<[u8; 512]> {
        sector(self.record_start(page)?)
    }

    pub fn record(&self, page: u32, buf: &mut [u8; PAGE]) -> Option<()> {
        let base = self.record_start(page)?;
        for (i, chunk) in buf.chunks_exact_mut(512).enumerate() {
            chunk.copy_from_slice(&sector(base + i as u32)?);
        }
        if buf[PAGE - 1] != 12 {
            return None;
        }
        Some(())
    }

    #[cfg(not(feature = "reading-room"))]
    pub fn render(&self, page: u32, mono: bool) -> Option<()> {
        let mut buf = [0u8; PAGE];
        self.record(page, &mut buf)?;
        let text = core::str::from_utf8(&buf[..PAGE - 1]).ok()?.trim_end();
        if text.is_empty()
            || text.lines().count() > packed::TEXT_ROWS
            || text
                .lines()
                .any(|line| line.chars().count() > packed::TEXT_COLS)
        {
            return None;
        }
        // SAFETY: reader owns the pool until display submission. The gray
        // output and packed scratch slots do not overlap the IPC buffer.
        let (frame, scratch) = unsafe { &mut *FRAMES }.split_at_mut(SIZE);
        if mono {
            packed::render_text((&mut frame[..packed::LEN]).try_into().ok()?, text);
        } else {
            let bits: &mut packed::Mono = (&mut scratch[..packed::LEN]).try_into().ok()?;
            packed::render_text(bits, text);
            for (i, pixel) in frame.iter_mut().enumerate() {
                *pixel = packed::pixel(bits, i);
            }
        }
        Some(())
    }
}
