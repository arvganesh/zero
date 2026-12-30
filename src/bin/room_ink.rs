//! Grayscale drawing primitives in the unprivileged ARM32 reader.
use inklab::{HEIGHT, Page, WIDTH};

static ATLAS: &[u8] = include_bytes!(env!("INKLAB_ATLAS"));
pub struct Ink<'a> {
    pub frame: &'a mut Page,
    mask: u8,
}
pub const BLACK: u8 = 17;
pub const GRAY: u8 = 85;
pub const PAPER: u8 = 255;
pub const RULE: u8 = 187;
pub const SMALL: usize = 0;
pub const LABEL: usize = 1;
pub const BOLD: usize = 2;
pub const TEXT: usize = 4;
pub const HEAD: usize = 6;
pub const HERO: usize = 7;
pub const LOGO: usize = 8;

fn glyph(face: usize, ch: char) -> &'static [u8] {
    let n = match ch {
        '‘' => 128,
        '’' => 129,
        '“' => 130,
        '”' => 131,
        '–' => 132,
        '—' => 133,
        '…' => 134,
        '•' => 135,
        ' '..='ÿ' => ch as usize,
        _ => 63,
    };
    let k = (face * 256 + n) * 4;
    let off = u32::from_le_bytes(ATLAS[k..k + 4].try_into().unwrap()) as usize;
    &ATLAS[off..]
}
pub fn width(f: usize, t: &str) -> i32 {
    t.chars().map(|c| glyph(f, c)[0] as i32).sum()
}

// Return a UTF-8 boundary as soon as the next glyph would overflow.
pub fn fitting_prefix(f: usize, text: &str, mut room: i32) -> &str {
    for (i, ch) in text.char_indices() {
        room -= glyph(f, ch)[0] as i32;
        if room < 0 {
            return &text[..i];
        }
    }
    text
}

fn blend(dst: &mut u8, c: u8, alpha: u8) {
    let a = alpha as u16;
    *dst = ((c as u16 * a + *dst as u16 * (15 - a) + 7) / 15) as u8;
}

// Glyph rows are consecutive nibbles, with no byte padding at odd widths.
fn glyph_row(mut row: &mut [u8], data: &[u8], offset: usize, c: u8) {
    let mut bytes = &data[offset / 2..];
    if offset & 1 != 0 {
        blend(&mut row[0], c, bytes[0] & 15);
        row = &mut row[1..];
        bytes = &bytes[1..];
    }
    let (pairs, tail) = row.as_chunks_mut::<2>();
    let (alphas, rest) = bytes.split_at(pairs.len());
    for (pair, &alpha) in pairs.iter_mut().zip(alphas) {
        match alpha {
            0 => {}
            255 => *pair = [c; 2],
            _ => {
                blend(&mut pair[0], c, alpha >> 4);
                blend(&mut pair[1], c, alpha & 15);
            }
        }
    }
    if let [last] = tail {
        blend(last, c, rest[0] >> 4);
    }
}

impl<'a> Ink<'a> {
    pub fn new(frame: &'a mut Page) -> Self {
        Self { frame, mask: 0 }
    }

    // Invert the palette once per primitive. The 15-step alpha blend rounds
    // to nearest, so complementing both inputs complements its result exactly.
    pub fn clear(&mut self, dark: bool) {
        self.mask = if dark { 255 } else { 0 };
        self.frame.fill(PAPER ^ self.mask);
    }

    // The left pixel occupies the high nibble. A thumbnail keeps just
    // that pixel from each pair. The same mask complements both nibbles.
    pub fn cover_row(&mut self, x: usize, y: usize, src: &[u8], thumbnail: bool) {
        let start = y * WIDTH + x;
        let width = if thumbnail { src.len() } else { 2 * src.len() };
        let row = &mut self.frame[start..start + width];
        if thumbnail {
            for (pixel, &byte) in row.iter_mut().zip(src) {
                *pixel = ((byte ^ self.mask) >> 4) * 17;
            }
        } else {
            let (pairs, _) = row.as_chunks_mut::<2>();
            for (pair, &byte) in pairs.iter_mut().zip(src) {
                let b = byte ^ self.mask;
                *pair = [(b >> 4) * 17, (b & 15) * 17];
            }
        }
    }

    // Return only nonempty spans. Both rectangles and text clip once per shape.
    fn rows(&mut self, x: i32, y: i32, w: i32, h: i32) -> impl Iterator<Item = &mut [u8]> {
        let left = x.max(0) as usize;
        let right = (x + w).clamp(0, WIDTH as i32) as usize;
        let top = y.max(0) as usize;
        let bottom = (y + h).clamp(0, HEIGHT as i32) as usize;
        let (rows, _) = self.frame.as_chunks_mut::<WIDTH>();
        let visible = if left < right && top < bottom {
            &mut rows[top..bottom]
        } else {
            &mut []
        };
        visible.iter_mut().map(move |row| &mut row[left..right])
    }

    // Keep one copy of the common rectangle path in the ARM32 image.
    #[inline(never)]
    pub fn rect(&mut self, x: i32, y: i32, w: i32, h: i32, c: u8) {
        let c = c ^ self.mask;
        for row in self.rows(x, y, w, h) {
            match row {
                [pixel] => *pixel = c,
                span => span.fill(c),
            }
        }
    }

    pub fn dot(&mut self, x: i32, y: i32, r: i32, c: u8) {
        let mut u = r;
        for j in 0..=r {
            while u * u + j * j > r * r {
                u -= 1;
            }
            self.rect(x - u, y + j, 2 * u + 1, 1, c);
            if j > 0 {
                self.rect(x - u, y - j, 2 * u + 1, 1, c);
            }
        }
    }
    pub fn line(&mut self, x: i32, y: i32, b: i32, d: i32, r: i32, c: u8) {
        let steps = (b - x).abs().max((d - y).abs()).max(1);
        for i in 0..=steps {
            self.dot(x + (b - x) * i / steps, y + (d - y) * i / steps, r, c);
        }
    }
    pub fn pill(&mut self, x: i32, y: i32, w: i32, h: i32, c: u8) {
        let r = h / 2;
        self.rect(x + r, y, w - h, h + 1, c);
        self.dot(x + r, y + r, r, c);
        self.dot(x + w - r, y + r, r, c);
    }
    pub fn text(&mut self, x: i32, y: i32, f: usize, s: &str, c: u8) -> i32 {
        let c = c ^ self.mask;
        let mut pen = x;
        for ch in s.chars() {
            let g = glyph(f, ch);
            let left = pen + g[1] as i8 as i32;
            let top = y - g[2] as i8 as i32;
            let w = g[3] as usize;
            // Skip the clipped prefix, keeping the original stride in nibbles.
            let mut offset = (-top).max(0) as usize * w + (-left).max(0) as usize;
            for row in self.rows(left, top, w as i32, g[4] as i32) {
                glyph_row(row, &g[5..], offset, c);
                offset += w;
            }
            pen += g[0] as i32;
        }
        pen
    }
    pub fn center(&mut self, x: i32, y: i32, f: usize, s: &str, c: u8) {
        self.text(x - width(f, s) / 2, y, f, s, c);
    }
    pub fn fit(&mut self, x: i32, y: i32, f: usize, s: &str, limit: i32, c: u8) {
        let line = fitting_prefix(f, s, limit);
        if line.len() == s.len() {
            self.text(x, y, f, s, c);
            return;
        }
        let prefix = fitting_prefix(f, line, limit - width(f, "…")).trim_end();
        let end = self.text(x, y, f, prefix, c);
        self.text(end, y, f, "…", c);
    }
    pub fn arrow(&mut self, x: i32, y: i32, d: i32, c: u8) {
        self.line(x - 17 * d, y, x + 17 * d, y, 2, c);
        for dir in [-1, 1] {
            self.line(x + 17 * d, y, x + 3 * d, y + dir * 14, 2, c);
        }
    }
    pub fn mark(&mut self, x: i32, y: i32, filled: bool, c: u8) {
        for u in -15i32..=15 {
            let h = 36 + u.abs() * 2 / 3;
            if filled || u.abs() > 11 {
                self.rect(x + u, y - 22, 1, h, c);
            } else {
                self.rect(x + u, y - 22, 1, 4, c);
                self.rect(x + u, y - 26 + h, 1, 4, c);
            }
        }
    }
    pub fn book(&mut self, x: i32, y: i32, s: i32, c: u8) {
        for side in [-1, 1] {
            for j in 0..s {
                let v = (s - j) * (s - j) * 3 / (s * 10);
                let u = x + side * j;
                let t = y - s * 2 / 3 + v;
                self.rect(u, t, 1, 4, c);
                self.rect(u, t + s * 7 / 6, 1, 4, c);
                if j < 2 || j > s - 5 {
                    self.rect(u, t, 1, s * 7 / 6, c);
                }
            }
        }
    }
    pub fn list(&mut self, x: i32, y: i32, c: u8) {
        for v in [-14, 0, 14] {
            self.dot(x - 18, y + v, 3, c);
            self.rect(x - 7, y + v - 2, 30, 4, c);
        }
    }
    pub fn home(&mut self, x: i32, y: i32, c: u8) {
        for d in [-1, 1] {
            self.line(x, y - 23, x + 23 * d, y - 3, 2, c);
            self.rect(x + 17 * d - 2, y - 6, 4, 26, c);
        }
        self.rect(x - 19, y + 17, 38, 4, c);
        self.rect(x - 5, y + 4, 10, 14, c);
    }

    // A pen-and-ink seascape. Fixed seed keeps the paper texture identical on redraw.
    pub fn coast(&mut self) {
        let mut seed = 724738u32;
        let mut rand = |m: i32| {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            ((seed >> 8) % m as u32) as i32
        };
        self.rect(0, 139, 1272, 598, 238);
        self.dot(817, 355, 114, PAPER);
        for _ in 0..4200 {
            let x = rand(1272);
            let y = 140 + rand(400);
            if x < 660 && y < 504 {
                continue;
            }
            if (x - 817) * (x - 817) + (y - 355) * (y - 355) > 114 * 114 {
                self.rect(x, y, rand(5) + 1, 1, 204);
            }
        }
        for (x, y, w) in [
            (630, 265, 104),
            (664, 276, 195),
            (1096, 336, 182),
            (1130, 325, 98),
            (519, 462, 110),
            (584, 454, 68),
        ] {
            self.rect(x, y, w, 2, 187);
        }
        // Distant ridges and ripples.
        for (p, shade) in [(0, 187), (1, 136)] {
            let mut r = 0;
            for x in 0..1272 {
                if x % 5 == 0 {
                    r = (r + rand(7) - 3).clamp(-8, 8);
                }
                let ridge = if p == 0 {
                    (115 - (x - 734i32).abs() / 3).max(0)
                } else {
                    (85 - (x - 876i32).abs() / 4).max(0)
                };
                let y = 568 - ridge + r;
                self.rect(x, y, 1, 590 - y, shade);
                if rand(4) == 0 {
                    self.line(x, y + 2, x - 8, y + 10, 0, shade + 34);
                }
            }
        }
        self.rect(0, 574, 1272, 163, 238);
        self.rect(0, 574, 1272, 2, 102);
        for _ in 0..1170 {
            let x = rand(1272);
            let y = 577 + rand(160);
            let a = (x - 670i32).abs();
            let shade = if a < rand(160) {
                PAPER
            } else {
                [102, 153, 187, 204, 255][rand(5) as usize]
            };
            self.rect(x, y, 3 + rand(18 + (y - 575) / 4), 1 + rand(3), shade);
        }
        // Rocky headland.
        let mut edge = 0;
        for x in 654..1272 {
            if x % 4 == 0 {
                edge = (edge + rand(11) - 5).clamp(-12, 12);
            }
            let t = (x - 654).min(369);
            let y = 744 - t * 2 / 3 - (x - 1023).max(0) / 5 + edge + (t % 63) / 6;
            self.rect(x, y, 1, 737 - y, 34);
            for _ in 0..3 {
                let v = y + rand(160);
                let len = rand(33) + 6;
                if v + len < 736 {
                    self.line(
                        x,
                        v,
                        x - len / 2,
                        v + len,
                        0,
                        if rand(3) == 0 { 136 } else { 68 },
                    );
                }
            }
        }
        for (x, base, h) in [
            (1170, 494, 84),
            (1190, 478, 122),
            (1226, 486, 92),
            (1260, 495, 155),
            (920, 585, 76),
            (895, 597, 49),
        ] {
            self.rect(x - 2, base - h, 4, h, BLACK);
            for i in 0..h * 4 / 5 {
                let w = rand(3 + i / 4);
                self.line(
                    x,
                    base - h + i,
                    x + if i % 2 == 0 { w } else { -w },
                    base - h + i + w / 2,
                    1,
                    BLACK,
                );
            }
        }
        // Keeper's cottage, pitched roof, windows and chimney.
        self.rect(1058, 447, 94, 55, BLACK);
        self.rect(1062, 450, 53, 46, PAPER);
        self.rect(1124, 404, 10, 27, BLACK);
        for j in 0..36 {
            self.rect(1088 - j, 415 + j, 36 + j * 2, 1, BLACK);
            if j > 6 {
                self.rect(1088 - j + 6, 415 + j, 2 * j - 12, 1, PAPER);
            }
        }
        self.rect(1083, 434, 9, 11, BLACK);
        for i in [1069, 1098, 1124, 1140] {
            self.rect(i, 462, 9, 15, if i > 1115 { PAPER } else { BLACK });
        }
        // Lighthouse with a dark gallery and a sunlit lantern.
        let x = 996;
        for y in 318..526 {
            let w = 24 + (y - 318) / 14;
            self.rect(x - w - 3, y, 2 * w + 7, 1, BLACK);
            self.rect(
                x - w,
                y,
                2 * w,
                1,
                if (371..416).contains(&y) { 34 } else { PAPER },
            );
            self.rect(
                x + w / 3,
                y,
                w * 2 / 3,
                1,
                if (371..416).contains(&y) { BLACK } else { 119 },
            );
            if y % 4 == 0 {
                self.rect(x + w / 3 - 4, y, w * 2 / 3 + 4, 1, BLACK);
            }
        }
        for y in [345, 431, 477] {
            self.rect(x - 10, y, 10, 20, BLACK);
        }
        self.rect(x - 46, 308, 93, 10, BLACK);
        self.rect(x - 40, 318, 81, 7, BLACK);
        self.rect(x - 45, 289, 91, 3, BLACK);
        for i in -4..=4 {
            self.rect(x + i * 11, 289, 2, 21, BLACK);
        }
        self.rect(x - 24, 251, 48, 55, BLACK);
        self.rect(x - 19, 258, 38, 28, PAPER);
        self.rect(x - 2, 258, 4, 28, BLACK);
        self.line(x, 209, x, 244, 2, BLACK);
        self.dot(x, 224, 5, BLACK);
        for i in 0..25 {
            self.rect(x - i * 4 / 3, 230 + i, 1 + i * 8 / 3, 1, BLACK);
        }
        self.rect(x - 46, 522, 92, 8, BLACK);
        for (x, y, s) in [
            (695, 356, 17),
            (747, 321, 12),
            (774, 367, 10),
            (1095, 256, 15),
            (1141, 221, 10),
        ] {
            for d in [-1, 1] {
                self.line(x, y, x + d * s / 2, y - s / 2, 1, BLACK);
                self.line(x + d * s / 2, y - s / 2, x + d * s, y - s / 3, 1, BLACK);
            }
        }
        self.rect(0, 736, 1272, 2, BLACK);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inverse_palette_preserves_blending() {
        for fg in 0..=255 {
            for bg in 0..=255 {
                for alpha in 0..=15 {
                    let (mut light, mut dark) = (bg, !bg);
                    blend(&mut light, fg, alpha);
                    blend(&mut dark, !fg, alpha);
                    let coverage = u32::from(alpha);
                    let sum = u32::from(fg) * coverage + u32::from(bg) * (15 - coverage);
                    assert_eq!(u32::from(light), (sum + 7) / 15);
                    assert_eq!(light, !dark);
                }
            }
        }
    }

    #[test]
    fn clipped_glyph_rows_match_individual_nibbles() {
        // Vary the first packed byte, row parity, left clip and every width
        // the atlas can encode. Guard both sides of the destination.
        for seed in 0u8..=255 {
            let data: [u8; 131] = core::array::from_fn(|i| seed.wrapping_add((19 * i) as u8));
            for start in 0..8usize {
                for len in 1..=255 {
                    let fg = ((len + start) * 7) as u8;
                    let mut row: [u8; 257] = core::array::from_fn(|i| (131 * i) as u8);
                    let mut expected = row;
                    for (pixel, i) in expected[1..=len].iter_mut().zip(start..) {
                        let byte = data[i / 2];
                        let alpha = if i % 2 == 0 { byte >> 4 } else { byte & 15 };
                        blend(pixel, fg, alpha);
                    }
                    let src = &data[..(start + len).div_ceil(2)];
                    glyph_row(&mut row[1..=len], src, start, fg);
                    assert_eq!(row, expected, "seed={seed} start={start} len={len}");
                }
            }
        }
    }

    #[test]
    fn covers_expand_left_pixel_first() {
        let mut pixels = vec![0; WIDTH * HEIGHT];
        let mut ink = Ink::new(pixels.as_mut_slice().try_into().unwrap());
        let packed = [0x0f, 0x1e, 0x32, 0xec];
        for dark in [false, true] {
            ink.clear(dark);
            ink.cover_row(2, 1, &packed, false);
            ink.cover_row(2, 2, &packed, true);
            let mask = if dark { 255 } else { 0 };
            let full = [0, 255, 17, 238, 51, 34, 238, 204];
            let small = [0, 17, 51, 238];
            assert_eq!(ink.frame[WIDTH + 2..WIDTH + 10], full.map(|p| p ^ mask));
            assert_eq!(
                ink.frame[2 * WIDTH + 2..2 * WIDTH + 6],
                small.map(|p| p ^ mask)
            );
        }
    }

    #[test]
    fn fitting_stops_at_a_character_boundary() {
        let title = "Été — 東京";
        for (end, _) in title.char_indices() {
            let prefix = &title[..end];
            assert_eq!(fitting_prefix(HEAD, title, width(HEAD, prefix)), prefix);
        }
        assert_eq!(fitting_prefix(HEAD, title, width(HEAD, title)), title);
    }
}
