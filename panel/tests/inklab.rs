//! Render real InkLab pages into the panel's padded, gray8 staging buffer.
use inklab::{HEIGHT, Page, SIZE, WIDTH, packed, render};
use inklab_panel::{
    Controller, Error, Format, Layout, Panel, Rect, Rotation, Source, Ticket, blit,
};

const PADDING: usize = 17; // Non-power-of-two pitch catches implicit row alignment.
const POISON: u8 = 0xa5;
const OUTPUT: Layout = Layout {
    width: WIDTH,
    height: HEIGHT,
    pitch: WIDTH + PADDING,
};

fn source(mono: &packed::Mono) -> Source<'_> {
    Source {
        pixels: mono,
        layout: Layout {
            width: WIDTH,
            height: HEIGHT,
            pitch: WIDTH.div_ceil(8),
        },
        format: Format::MonoMsb,
    }
}

// Render the expected result independently through InkLab's 8-bit path.
// Report the first differing coordinate rather than dumping a whole page.
struct Reference<'a> {
    gray: &'a mut Page,
    page: u32,
    pending: Option<Ticket>,
}

impl Controller for Reference<'_> {
    fn try_submit(&mut self, id: Ticket, frame: &[u8], layout: Layout, dirty: Rect) -> bool {
        assert!(self.pending.replace(id).is_none());
        assert_eq!(layout, OUTPUT);
        assert_eq!(dirty, OUTPUT.full());
        assert_eq!(frame.len(), OUTPUT.pitch * HEIGHT);
        self.page += 1;
        let page = self.page;
        render(self.gray, page);
        for (y, row) in frame.chunks_exact(layout.pitch).enumerate() {
            let expected = &self.gray[y * WIDTH..(y + 1) * WIDTH];
            if let Some(x) = row[..WIDTH].iter().zip(expected).position(|(a, b)| a != b) {
                panic!(
                    "page {page} pixel ({x}, {y}): expected {}, got {}",
                    expected[x], row[x]
                );
            }
            assert_eq!(
                &row[WIDTH..],
                &[POISON; PADDING],
                "page {page} overwrote row {y} padding"
            );
        }
        true
    }

    fn completed(&mut self) -> Option<Ticket> {
        self.pending.take()
    }
}

#[test]
fn all_26_offsets_match_the_gray8_renderer_through_panel_handoff() {
    // InkLab advances by seven lines modulo 26. Consecutive pages cover every offset.
    // Heap-backed arrays avoid large frames on Rust's test thread stack.
    let mut bits = vec![0u8; packed::LEN];
    let mono: &mut packed::Mono = bits.as_mut_slice().try_into().unwrap();
    let mut pixels = vec![0u8; SIZE];
    let controller = Reference {
        gray: pixels.as_mut_slice().try_into().unwrap(),
        page: 0,
        pending: None,
    };
    // The controller contract takes perpetual ownership of one staging allocation.
    let scanout = vec![POISON; OUTPUT.pitch * HEIGHT].leak();
    let mut panel = Panel::new(controller, OUTPUT, scanout).unwrap();
    for page in 1..=26 {
        packed::render(mono, page);
        let ticket = panel
            .present(source(mono), OUTPUT.full(), Rotation::R0)
            .unwrap();
        assert_eq!(panel.pending(), Some(ticket));
        assert_eq!(
            panel.present(source(mono), OUTPUT.full(), Rotation::R0),
            Err(Error::Busy)
        );
        assert_eq!(panel.poll(), Ok(Some(ticket)));
        assert_eq!(panel.pending(), None);
    }
}

#[test]
fn non_byte_aligned_text_patch_preserves_every_other_pixel() {
    let mut bits = vec![0u8; packed::LEN];
    let mono: &mut packed::Mono = bits.as_mut_slice().try_into().unwrap();
    let mut pixels = vec![0u8; SIZE];
    let gray: &mut Page = pixels.as_mut_slice().try_into().unwrap();
    packed::render(mono, 42);
    render(gray, 42);
    let rect = Rect {
        x: 101,
        y: 216,
        width: 511,
        height: 173,
    };
    let mut target = vec![POISON; OUTPUT.pitch * HEIGHT];
    assert_eq!(
        blit(source(mono), &mut target, OUTPUT, rect, Rotation::R0),
        Ok(rect)
    );
    for (y, row) in target.chunks_exact(OUTPUT.pitch).enumerate() {
        let mut expected = [POISON; OUTPUT.pitch];
        if (rect.y..rect.y + rect.height).contains(&y) {
            let start = WIDTH * y + rect.x;
            expected[rect.x..rect.x + rect.width].copy_from_slice(&gray[start..start + rect.width]);
        }
        assert!(row == expected, "partial update mismatch at row {y}");
    }
}

#[test]
fn grayscale_candidate_geometries_preserve_full_width_and_row_padding() {
    // Two independently published geometries. Neither identifies a physical unit.
    for (w, h) in [(1264, 1680), (1272, 1696)] {
        let layout = Layout {
            width: w,
            height: h,
            pitch: w,
        };
        let output = Layout::aligned_gray(w, h, 64).unwrap();
        let pixels: Vec<u8> = (0..w * h).map(|i| (i / w + i % w) as u8).collect();
        let mut staging = vec![POISON; output.bytes(Format::Gray8).unwrap()];
        let image = Source {
            pixels: &pixels,
            layout,
            format: Format::Gray8,
        };
        let r = blit(image, &mut staging, output, layout.full(), Rotation::R0).unwrap();
        assert_eq!(r, layout.full());
        for (y, row) in staging.chunks_exact(output.pitch).enumerate() {
            assert_eq!(&row[..w], &pixels[y * w..y * w + w]);
            assert!(row[w..].iter().all(|b| *b == POISON));
        }
    }
}
