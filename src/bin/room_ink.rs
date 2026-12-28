//! Grayscale drawing primitives in the unprivileged ARM32 reader.
use inklab::{HEIGHT, Page, WIDTH};

static ATLAS: &[u8] = include_bytes!(env!("INKLAB_ATLAS"));
pub struct Ink<'a>(pub &'a mut Page);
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

impl Ink<'_> {
    pub fn rect(&mut self, x: i32, y: i32, w: i32, h: i32, c: u8) {
        let a = x.max(0) as usize;
        let b = (x + w).min(WIDTH as i32).max(0) as usize;
        if a >= b {
            return;
        }
        for j in y.max(0)..(y + h).min(HEIGHT as i32) {
            let pos = j as usize * WIDTH;
            self.0[pos + a..pos + b].fill(c);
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
        let mut pen = x;
        for ch in s.chars() {
            let g = glyph(f, ch);
            let left = pen + g[1] as i8 as i32;
            let top = y - g[2] as i8 as i32;
            let w = g[3] as usize;
            for row in 0..g[4] as usize {
                let v = top + row as i32;
                if !(0..HEIGHT as i32).contains(&v) {
                    continue;
                }
                for col in 0..w {
                    let u = left + col as i32;
                    if !(0..WIDTH as i32).contains(&u) {
                        continue;
                    }
                    let i = row * w + col;
                    let byte = g[5 + i / 2];
                    let a = if i & 1 == 0 { byte >> 4 } else { byte & 15 } as u16;
                    let target = &mut self.0[v as usize * WIDTH + u as usize];
                    *target = ((c as u16 * a + *target as u16 * (15 - a) + 7) / 15) as u8;
                }
            }
            pen += g[0] as i32;
        }
        pen
    }
    pub fn center(&mut self, x: i32, y: i32, f: usize, s: &str, c: u8) {
        self.text(x - width(f, s) / 2, y, f, s, c);
    }
    pub fn fit(&mut self, x: i32, y: i32, f: usize, s: &str, limit: i32, c: u8) {
        if width(f, s) <= limit {
            self.text(x, y, f, s, c);
            return;
        }
        let mut left = limit - width(f, "…");
        for (i, ch) in s.char_indices() {
            left -= glyph(f, ch)[0] as i32;
            if left < 0 {
                let end = self.text(x, y, f, s[..i].trim_end(), c);
                self.text(end, y, f, "…", c);
                return;
            }
        }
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
