//! ARM EABI fbdev + MediaTek HWTCON v2. The kernel owns waveform selection
//! tables, temperature compensation, panel power and VCOM.
use super::request;
use crate::{HEIGHT, PIXELS, WIDTH};
use std::{
    fs::{File, OpenOptions},
    io,
    os::fd::AsRawFd,
    time::{Duration, Instant},
};

const FB: &str = if cfg!(fixture) {
    "/dev/zero_epd"
} else {
    "/dev/fb0"
};
const FULL: [usize; 4] = [0, 0, WIDTH, HEIGHT];
const SEND: u32 = 0x4060_462e;
const WAIT: u32 = 0xc008_462f;

extern "C" {
    fn mmap(addr: *mut u8, length: usize, prot: i32, flags: i32, fd: i32, offset: i64) -> *mut u8;
    fn munmap(addr: *mut u8, length: usize) -> i32;
}

fn stride(fix: &[u32; 17], var: &[u32; 40]) -> io::Result<usize> {
    let pitch = fix[11] as usize;
    // fb_fix_screeninfo.id, smem_len, type, visual, line_length. Reject
    // rotated, panned, inverted, color and truncated buffers.
    if fix[..3]
        != [
            u32::from_le_bytes(*b"hwtc"),
            u32::from_le_bytes(*b"on_v"),
            u32::from_le_bytes(*b"2\0\0\0"),
        ]
        || fix[6] != 0
        || fix[8] != 1
        || !(WIDTH..=8192).contains(&pitch)
        || (fix[5] as usize) < pitch * HEIGHT
        || var[0] as usize != WIDTH
        || var[1] as usize != HEIGHT
        || !(WIDTH..=pitch).contains(&(var[2] as usize))
        || (var[3] as usize) < HEIGHT
        || var[4..8] != [0, 0, 8, 1]
        || var[20] != 0
        || var[34] != 0
    {
        return Err(io::Error::other("unsupported HWTCON mode"));
    }
    Ok(pitch)
}

fn inspect(file: &File) -> io::Result<usize> {
    let mut fix = [0u32; 17];
    let mut var = [0u32; 40];
    request(file, 0x4602, &mut fix)?;
    request(file, 0x4600, &mut var)?;
    println!(
        "ZERO fb id={:x?} {}x{} bpp={} gray={} rotate={} stride={} bytes={}",
        &fix[..4],
        var[0],
        var[1],
        var[6],
        var[7],
        var[34],
        fix[11],
        fix[5]
    );
    stride(&fix, &var)
}

pub fn probe() -> io::Result<()> {
    inspect(&File::open(FB)?).map(|_| ())
}

// Compare cached RAM, never read the write-combined framebuffer. Align
// the changed bounding box outward to whole 8-pixel tiles.
fn dirty(old: &[u8], new: &[u8]) -> Option<[usize; 4]> {
    let (mut left, mut top, mut right, mut bottom) = (WIDTH, HEIGHT, 0, 0);
    for (y, (a, b)) in old
        .chunks_exact(WIDTH)
        .zip(new.chunks_exact(WIDTH))
        .enumerate()
    {
        if a == b {
            continue;
        }
        top = top.min(y);
        bottom = y + 1;
        if let Some(x) = a[..left].iter().zip(b).position(|(p, q)| p != q) {
            left = x;
        }
        if let Some(x) = a[right..]
            .iter()
            .zip(&b[right..])
            .rposition(|(p, q)| p != q)
        {
            right += x + 1;
        }
    }
    if bottom == 0 {
        return None;
    }
    left &= !7;
    top &= !7;
    Some([
        top,
        left,
        ((right + 7) & !7) - left,
        ((bottom + 7) & !7) - top,
    ])
}

pub struct Display {
    file: File,
    ptr: *mut u8,
    pitch: usize,
    previous: Vec<u8>,
    marker: u32,
    partials: u8,
    #[cfg(fixture)]
    mirror: super::fixture::Mirror,
}

impl Display {
    pub fn open() -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).open(FB)?;
        let pitch = inspect(&file)?;
        #[cfg(fixture)]
        let mirror = super::fixture::Mirror::new()?;
        // SAFETY: offset zero, validated smem_len, PROT_READ|WRITE, MAP_SHARED.
        let ptr = unsafe {
            mmap(
                std::ptr::null_mut(),
                pitch * HEIGHT,
                3,
                1,
                file.as_raw_fd(),
                0,
            )
        };
        if ptr as isize == -1 {
            return Err(io::Error::last_os_error());
        }
        if ptr.is_null() {
            return Err(io::Error::other("null framebuffer"));
        }
        Ok(Self {
            file,
            ptr,
            pitch,
            previous: vec![255; PIXELS],
            marker: 0,
            partials: 0,
            #[cfg(fixture)]
            mirror,
        })
    }

    pub fn show(&mut self, pixels: &[u8], home_transition: bool) -> io::Result<()> {
        assert_eq!(pixels.len(), PIXELS);
        let full = self.marker == 0 || home_transition || self.partials >= 7;
        let rect = if full {
            FULL
        } else if let Some(r) = dirty(&self.previous, pixels) {
            r
        } else {
            return Ok(());
        };
        let [top, left, w, h] = rect;
        for y in top..top + h {
            let src = &pixels[y * WIDTH + left..][..w];
            // SAFETY: rect bounded by WIDTH x HEIGHT, pitch >= WIDTH,
            // mapping lives until Drop. No alias into the source cache.
            unsafe {
                std::ptr::copy_nonoverlapping(src.as_ptr(), self.ptr.add(y * self.pitch + left), w);
            }
            self.previous[y * WIDTH + left..][..w].copy_from_slice(src);
        }
        self.marker = self
            .marker
            .checked_add(1)
            .ok_or_else(|| io::Error::other("marker exhausted"))?;
        // mxcfb_update_data: rect, GC16/GL16, mode, marker, TEMP_USE_AMBIENT.
        // Keep flags, dither, alternate buffers, swipe and vendor tail zero.
        let mut u = [0u32; 24];
        u[..4].copy_from_slice(&rect.map(|v| v as u32));
        u[4..8].copy_from_slice(&[if full { 2 } else { 3 }, full as u32, self.marker, 0x1000]);
        request(&self.file, SEND, &mut u)?;
        let start = Instant::now();
        request(&self.file, WAIT, &mut [self.marker, 0])?;
        // This GPL revision logs a 5 s timeout but returns zero.
        if start.elapsed() >= Duration::from_secs(5) {
            return Err(io::Error::new(io::ErrorKind::TimedOut, "HWTCON marker"));
        }
        self.partials = if full { 0 } else { self.partials + 1 };
        #[cfg(fixture)]
        {
            println!(
                "ZERO epd marker={} full={} rect={rect:?}",
                self.marker, full
            );
            self.mirror.show(&self.file, pixels)?;
        }
        Ok(())
    }
}
impl Drop for Display {
    fn drop(&mut self) {
        // SAFETY: sole owner of this mmap, no borrowed slices escape.
        unsafe {
            munmap(self.ptr, self.pitch * HEIGHT);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dirty_tiles() {
        let old = vec![0; PIXELS];
        let mut new = old.clone();
        assert_eq!(dirty(&old, &new), None);
        new[WIDTH * 10 + 21] = 1;
        assert_eq!(dirty(&old, &new), Some([8, 16, 8, 8]));
        new[PIXELS - 1] = 1;
        new[0] = 1;
        assert_eq!(dirty(&old, &new), Some(FULL));
    }
    #[test]
    fn reject_bad_modes() {
        let mut f = [0; 17];
        let mut v = [0; 40];
        f[..3].copy_from_slice(&[0x63747768, 0x765f6e6f, 50]);
        f[5] = 1280 * 1696;
        f[8] = 1;
        f[11] = 1280;
        v[..8].copy_from_slice(&[1272, 1696, 1280, 1696, 0, 0, 8, 1]);
        assert_eq!(stride(&f, &v).unwrap(), 1280);
        for (i, value) in [(0, 0), (5, 1), (6, 1), (8, 2), (11, u32::MAX)] {
            let mut bad = f;
            bad[i] = value;
            assert!(stride(&bad, &v).is_err());
        }
        for (i, value) in [(0, 1264), (3, 500), (4, 1), (6, 32), (7, 2), (34, 1)] {
            let mut bad = v;
            bad[i] = value;
            assert!(stride(&f, &bad).is_err());
        }
    }
}
