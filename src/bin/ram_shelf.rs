//! Immutable simulator shelves. The reader has no writable shelf mapping.

pub(super) const BASE: usize = 0x4800_0000;
#[cfg(feature = "bellatrix-usb")]
pub(super) const APPEND_BASE: usize = 0x4a00_0000;
pub(super) const CAPACITY: usize = 16 << 20;
const HEADER: usize = 4096;
const RECORD: usize = 8192;
const LIMIT: usize = (CAPACITY - HEADER) / RECORD;
const _: () = assert!(BASE.is_multiple_of(1 << 21) && CAPACITY.is_multiple_of(1 << 21));

use inklab::journal::crc32;

pub struct Book {
    records: &'static [[u8; RECORD]],
    pub pages: u32,
}

impl Book {
    pub fn mount() -> Option<Self> {
        // SAFETY: the baseline is sealed before scheduling, mapped RO and XN.
        Self::parse(unsafe { core::slice::from_raw_parts(BASE as *const u8, CAPACITY) })
    }

    #[cfg(feature = "bellatrix-usb")]
    pub fn receive_append(attachment: u32) -> Option<Self> {
        let status: u32;
        // SAFETY: SVC 18 accepts an attachment word. Only success hands off a sealed
        // second bank. Never create a reference while the service can write.
        unsafe {
            core::arch::asm!("svc #18", inout("r0") attachment => status, out("r1") _, options(nostack))
        };
        if status != 1 {
            return None;
        }
        // SAFETY: the service cannot run again and the bank is now RO and XN.
        Self::parse(unsafe { core::slice::from_raw_parts(APPEND_BASE as *const u8, CAPACITY) })
    }

    fn parse(image: &'static [u8]) -> Option<Self> {
        let (header, body) = image.split_at(HEADER);
        let field = |at| u32::from_le_bytes(header[at..at + 4].try_into().unwrap());
        let pages = field(8);
        let len = field(12) as usize;
        if &header[..8] != b"ZERORAM1"
            || !(1..=LIMIT).contains(&(pages as usize))
            || len != pages as usize * RECORD
            || header[20..].iter().any(|&b| b != 0)
        {
            return None;
        }
        let payload = body.get(..len)?;
        let (records, remainder) = payload.as_chunks::<RECORD>();
        if !remainder.is_empty()
            || crc32(payload) != field(16)
            || records.iter().any(|r| r[RECORD - 1] != 0x0c)
        {
            return None;
        }
        Some(Self { records, pages })
    }

    pub fn slice(&self, start: u32, end: u32) -> Option<Self> {
        if start >= end {
            return None;
        }
        let records = self.records.get(start as usize..end as usize)?;
        Some(Self {
            records,
            pages: end - start,
        })
    }

    fn get(&self, page: u32) -> Option<&[u8; RECORD]> {
        self.records.get(page.checked_sub(1)? as usize)
    }

    pub fn record_prefix(&self, page: u32) -> Option<[u8; 512]> {
        self.get(page)?[..512].try_into().ok()
    }

    pub fn record(&self, page: u32, buf: &mut [u8; RECORD]) -> Option<()> {
        buf.copy_from_slice(self.get(page)?);
        Some(())
    }
}
