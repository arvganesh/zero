//! Eight binary pixels per byte, MSB first. Shared with the grayscale renderer
//! only at the glyph source. No unpacking is required for IPC or sampling.
use crate::{HEIGHT, LINES, SIZE, WIDTH};
use font8x8::legacy::BASIC_LEGACY;
const STRIDE: usize = WIDTH / 8;
pub const LEN: usize = STRIDE * HEIGHT;
pub type Mono = [u8; LEN];
const G: [[u8; 3]; 256] = {
    let mut table = [[255; 3]; 256];
    let mut bits = 0;
    while bits < 256 {
        let mut x = 0;
        while x < 24 {
            if bits & (1 << (x / 3)) != 0 {
                table[bits][x / 8] &= !(128 >> (x % 8));
            }
            x += 1;
        }
        bits += 1;
    }
    table
};

fn text(dst: &mut Mono, x: usize, y: usize, bytes: &[u8]) {
    debug_assert_eq!(x % 8, 0);
    for r in 0..8 {
        let start = (y + 3 * r) * STRIDE + x / 8;
        // Three scanlines share a glyph row. Emit the bytes directly to all
        // destinations instead of invoking two small memmoves per glyph row.
        let (first, tail) = dst[start..].split_at_mut(STRIDE);
        let (second, third) = tail.split_at_mut(STRIDE);
        let span = bytes.len() * 3;
        let rows = first[..span]
            .chunks_exact_mut(3)
            .zip(second[..span].chunks_exact_mut(3))
            .zip(third[..span].chunks_exact_mut(3));
        for (((a, b), c), &ch) in rows.zip(bytes) {
            let pixels = &G[BASIC_LEGACY[ch as usize][r] as usize];
            a.copy_from_slice(pixels);
            b.copy_from_slice(pixels);
            c.copy_from_slice(pixels);
        }
    }
}
pub fn render(dst: &mut Mono, page: u32) {
    dst.fill(255);
    text(dst, 96, 78, b"THE CROSSING");
    dst[141 * STRIDE + 12..142 * STRIDE - 12].fill(0);
    for i in 0..26 {
        text(
            dst,
            96,
            214 + i * 50,
            LINES[(i + page as usize * 7) % LINES.len()].as_bytes(),
        );
    }
    let mut number = page;
    let mut label = [b'0'; 4];
    for d in label.iter_mut().rev() {
        *d += (number % 10) as u8;
        number /= 10;
    }
    text(dst, (WIDTH / 2 - 48) & !7, 1570, &label);
}
pub fn pixel(buf: &Mono, i: usize) -> u8 {
    if buf[i / 8] & (128 >> (i % 8)) != 0 {
        255
    } else {
        0
    }
}
pub fn sample(buf: &Mono) -> u64 {
    let mut hash = 0xcbf29ce484222325u64;
    for i in (0..SIZE).step_by(1009) {
        hash = (hash ^ u64::from(pixel(buf, i))).wrapping_mul(1099511628211);
    }
    hash
}

// Fixed 24 × 24 glyphs with 96-pixel margins and a 36-pixel baseline step.
pub const TEXT_COLS: usize = (WIDTH - 192) / 24;
pub const TEXT_ROWS: usize = (HEIGHT - 192) / 36;

/// Render one pre-wrapped page. Unsupported scalars occupy one fallback cell.
pub fn render_text(dst: &mut Mono, page: &str) {
    dst.fill(255);
    for (row, line) in page.lines().take(TEXT_ROWS).enumerate() {
        let mut buf = [b' '; TEXT_COLS];
        for (cell, ch) in buf.iter_mut().zip(line.chars()) {
            *cell = match ch {
                ' '..='~' => ch as u8,
                '‘' | '’' => b'\'',
                '“' | '”' => b'"',
                '–' | '—' => b'-',
                _ => b'?',
            };
        }
        text(dst, 96, 96 + row * 36, &buf);
    }
}
