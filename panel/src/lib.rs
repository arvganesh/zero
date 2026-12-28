#![no_std]
#![forbid(unsafe_code)]
//! Portable pixel conversion and exclusive handoff of one dedicated staging buffer.
//! Coordinates use the top-left origin. Pitches are in bytes. A driver still needs
//! to implement submission, coherency, panel refresh, and actual completion events.

pub mod touch;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    Geometry,
    Pitch,
    Overflow,
    ShortBuffer,
    Region,
    Busy,
    Rejected,
    StaleAck,
    Exhausted,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Format {
    /// Each row starts on a byte boundary. High bit first, set means white.
    MonoMsb,
    /// Zero is black, 255 is white.
    Gray8,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Layout {
    pub width: usize,
    pub height: usize,
    pub pitch: usize,
}

impl Layout {
    /// Round each gray8 scanline up to an arbitrary byte multiple.
    /// Allocation base alignment remains a board-driver responsibility.
    pub fn aligned_gray(width: usize, height: usize, alignment: usize) -> Result<Self, Error> {
        if alignment == 0 {
            return Err(Error::Pitch);
        }
        let pitch = width
            .div_ceil(alignment)
            .checked_mul(alignment)
            .ok_or(Error::Overflow)?;
        let layout = Self {
            width,
            height,
            pitch,
        };
        layout.bytes(Format::Gray8)?;
        Ok(layout)
    }
    /// Require the complete allocation including padding after the final row.
    pub fn bytes(self, format: Format) -> Result<usize, Error> {
        if self.width == 0 || self.height == 0 {
            return Err(Error::Geometry);
        }
        let minimum = match format {
            Format::Gray8 => self.width,
            Format::MonoMsb => self.width.div_ceil(8),
        };
        if self.pitch < minimum {
            return Err(Error::Pitch);
        }
        self.pitch.checked_mul(self.height).ok_or(Error::Overflow)
    }
    pub fn full(self) -> Rect {
        Rect {
            x: 0,
            y: 0,
            width: self.width,
            height: self.height,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: usize,
    pub y: usize,
    pub width: usize,
    pub height: usize,
}

/// Rotation in clockwise quarter turns from the source to the display.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rotation {
    R0,
    R90,
    R180,
    R270,
}

#[derive(Clone, Copy)]
pub struct Source<'a> {
    pub pixels: &'a [u8],
    pub layout: Layout,
    pub format: Format,
}

const EXPAND: [[u8; 8]; 256] = {
    let mut rows = [[0; 8]; 256];
    let mut byte = 0;
    while byte < 256 {
        let mut bit = 0;
        while bit < 8 {
            if byte & (128 >> bit) != 0 {
                rows[byte][bit] = 255;
            }
            bit += 1;
        }
        byte += 1;
    }
    rows
};

fn expand(mut dst: &mut [u8], src: &[u8], mut x: usize) {
    while !dst.is_empty() {
        let start = x % 8;
        let n = dst.len().min(8 - start);
        dst[..n].copy_from_slice(&EXPAND[src[x / 8] as usize][start..start + n]);
        x += n;
        dst = &mut dst[n..];
    }
}

/// Convert only the source rectangle, returning the physical dirty rectangle.
/// All geometry checks precede the first write. Other pixels and padding persist.
pub fn blit(
    source: Source<'_>,
    dst: &mut [u8],
    output: Layout,
    r: Rect,
    rotation: Rotation,
) -> Result<Rect, Error> {
    let l = source.layout;
    if source.pixels.len() < l.bytes(source.format)? || dst.len() < output.bytes(Format::Gray8)? {
        return Err(Error::ShortBuffer);
    }
    let swapped = matches!(rotation, Rotation::R90 | Rotation::R270);
    let expected = if swapped {
        (l.height, l.width)
    } else {
        (l.width, l.height)
    };
    if (output.width, output.height) != expected {
        return Err(Error::Geometry);
    }
    let right = r.x.checked_add(r.width).ok_or(Error::Overflow)?;
    let bottom = r.y.checked_add(r.height).ok_or(Error::Overflow)?;
    if r.width == 0 || r.height == 0 || right > l.width || bottom > l.height {
        return Err(Error::Region);
    }
    let mut dirty = if swapped {
        Rect {
            width: r.height,
            height: r.width,
            ..r
        }
    } else {
        r
    };
    (dirty.x, dirty.y) = match rotation {
        Rotation::R0 => (r.x, r.y),
        Rotation::R90 => (l.height - bottom, r.x),
        Rotation::R180 => (l.width - right, l.height - bottom),
        Rotation::R270 => (r.y, l.width - right),
    };
    for y in r.y..bottom {
        let src = &source.pixels[y * l.pitch..(y + 1) * l.pitch];
        if rotation == Rotation::R0 {
            let row = &mut dst[y * output.pitch + r.x..y * output.pitch + right];
            match source.format {
                Format::Gray8 => row.copy_from_slice(&src[r.x..right]),
                Format::MonoMsb => expand(row, src, r.x),
            }
            continue;
        }
        for x in r.x..right {
            let (dx, dy) = match rotation {
                Rotation::R0 => (x, y),
                Rotation::R90 => (l.height - 1 - y, x),
                Rotation::R180 => (l.width - 1 - x, l.height - 1 - y),
                Rotation::R270 => (y, l.width - 1 - x),
            };
            dst[dy * output.pitch + dx] = match source.format {
                Format::Gray8 => src[x],
                Format::MonoMsb => EXPAND[src[x / 8] as usize][x % 8],
            };
        }
    }
    Ok(dirty)
}

/// Opaque within one controller instance. The driver's event queue must start empty.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ticket(u64);

/// A board adapter must only report an acknowledgment when the controller has
/// stopped accessing the submitted bytes. A rejected request retains no access.
/// Callers should wait for a completion interrupt before polling to avoid busy waits.
pub trait Controller {
    fn try_submit(&mut self, id: Ticket, frame: &[u8], layout: Layout, dirty: Rect) -> bool;
    fn completed(&mut self) -> Option<Ticket>;
}

/// Own a dedicated, initialized gray8 staging area for the life of this driver.
/// A dropped handle cannot unlock or return the static allocation. The original
/// source can be reused as soon as conversion finishes. The staging area stays
/// pinned to its transfer until the controller acknowledges the exact ticket.
pub struct Panel<C> {
    controller: C,
    layout: Layout,
    buffer: &'static mut [u8],
    pending: Option<Ticket>,
    sequence: u64,
}

impl<C: Controller> Panel<C> {
    pub fn new(controller: C, layout: Layout, storage: &'static mut [u8]) -> Result<Self, Error> {
        let bytes = layout.bytes(Format::Gray8)?;
        let buffer = storage.get_mut(..bytes).ok_or(Error::ShortBuffer)?;
        Ok(Self {
            controller,
            layout,
            buffer,
            pending: None,
            sequence: 0,
        })
    }
    pub fn pending(&self) -> Option<Ticket> {
        self.pending
    }
    pub fn present(
        &mut self,
        source: Source<'_>,
        dirty: Rect,
        rotation: Rotation,
    ) -> Result<Ticket, Error> {
        if self.pending.is_some() {
            return Err(Error::Busy);
        }
        let id = Ticket(self.sequence.checked_add(1).ok_or(Error::Exhausted)?);
        let physical = blit(source, self.buffer, self.layout, dirty, rotation)?;
        self.sequence = id.0;
        self.pending = Some(id);
        if !self
            .controller
            .try_submit(id, self.buffer, self.layout, physical)
        {
            self.pending = None;
            return Err(Error::Rejected);
        }
        Ok(id)
    }
    /// Timeouts and unrelated completions never release an in-flight frame.
    pub fn poll(&mut self) -> Result<Option<Ticket>, Error> {
        let Some(active) = self.pending else {
            return Ok(None);
        };
        let Some(id) = self.controller.completed() else {
            return Ok(None);
        };
        if id != active {
            return Err(Error::StaleAck);
        }
        self.pending = None;
        Ok(Some(id))
    }
}

#[cfg(test)]
mod tests {
    extern crate std;
    use super::*;
    use std::boxed::Box;

    fn gray(bytes: &[u8], width: usize, height: usize, pitch: usize) -> Source<'_> {
        Source {
            pixels: bytes,
            layout: Layout {
                width,
                height,
                pitch,
            },
            format: Format::Gray8,
        }
    }

    #[test]
    fn all_gray_rotations_keep_padding_intact() {
        let src = gray(&[1, 2, 3, 99, 4, 5, 6, 88], 3, 2, 4);
        for (rotation, width, height, expected) in [
            (Rotation::R0, 3, 2, [1, 2, 3, 4, 5, 6]),
            (Rotation::R90, 2, 3, [4, 1, 5, 2, 6, 3]),
            (Rotation::R180, 3, 2, [6, 5, 4, 3, 2, 1]),
            (Rotation::R270, 2, 3, [3, 6, 2, 5, 1, 4]),
        ] {
            let output = Layout::aligned_gray(width, height, 4).unwrap();
            let mut dst = [42; 13];
            assert_eq!(
                blit(src, &mut dst, output, src.layout.full(), rotation),
                Ok(output.full())
            );
            for y in 0..height {
                assert_eq!(
                    &dst[y * 4..y * 4 + width],
                    &expected[y * width..(y + 1) * width]
                );
                assert!(dst[y * 4 + width..(y + 1) * 4].iter().all(|v| *v == 42));
            }
            assert!(dst[height * 4..].iter().all(|v| *v == 42));
        }
    }

    #[test]
    fn every_partial_mono_rect_matches_scalar_reference() {
        let layout = Layout {
            width: 19,
            height: 2,
            pitch: 4,
        };
        let pixels = [0xc3, 0xe1, 0x2f, 0xde, 0x24, 0x87, 0x57, 0xad];
        let src = Source {
            pixels: &pixels,
            layout,
            format: Format::MonoMsb,
        };
        for rotation in [Rotation::R0, Rotation::R90, Rotation::R180, Rotation::R270] {
            let out = if matches!(rotation, Rotation::R0 | Rotation::R180) {
                Layout::aligned_gray(19, 2, 8).unwrap()
            } else {
                Layout::aligned_gray(2, 19, 8).unwrap()
            };
            for y in 0..2 {
                for x in 0..19 {
                    for width in 1..=19 - x {
                        let mut dst = [0x51; 152];
                        let mut expected = dst;
                        let rect = Rect {
                            x,
                            y,
                            width,
                            height: 1,
                        };
                        let physical = blit(src, &mut dst, out, rect, rotation).unwrap();
                        assert_eq!(physical.width * physical.height, width);
                        for i in x..x + width {
                            let (dx, dy) = match rotation {
                                Rotation::R0 => (i, y),
                                Rotation::R90 => (1 - y, i),
                                Rotation::R180 => (18 - i, 1 - y),
                                Rotation::R270 => (y, 18 - i),
                            };
                            assert!((physical.x..physical.x + physical.width).contains(&dx));
                            assert!((physical.y..physical.y + physical.height).contains(&dy));
                            expected[dy * out.pitch + dx] =
                                255 * ((pixels[y * 4 + i / 8] >> (7 - i % 8)) & 1);
                        }
                        assert_eq!(dst, expected);
                    }
                }
            }
        }
    }

    #[test]
    fn invalid_inputs_leave_output_unchanged() {
        let mut dst = [71; 8];
        let src = gray(&[1, 2, 3, 4], 2, 2, 2);
        let out = Layout::aligned_gray(2, 2, 4).unwrap();
        let r = out.full();
        for (s, l, q, error) in [
            (gray(&[1, 2, 3], 2, 2, 2), out, r, Error::ShortBuffer),
            (gray(&[255; 4], 2, 2, 1), out, r, Error::Pitch),
            (src, Layout { pitch: 1, ..out }, r, Error::Pitch),
            (
                src,
                Layout {
                    pitch: usize::MAX,
                    ..out
                },
                r,
                Error::Overflow,
            ),
            (src, Layout { width: 1, ..out }, r, Error::Geometry),
            (src, out, Rect { x: usize::MAX, ..r }, Error::Overflow),
            (src, out, Rect { y: 1, ..r }, Error::Region),
            (src, out, Rect { height: 0, ..r }, Error::Region),
        ] {
            assert_eq!(blit(s, &mut dst, l, q, Rotation::R0), Err(error));
            assert_eq!(dst, [71; 8]);
        }
        assert_eq!(
            blit(src, &mut dst[..7], out, r, Rotation::R0),
            Err(Error::ShortBuffer)
        );
        assert_eq!(dst, [71; 8]);
        assert_eq!(Layout::aligned_gray(7, 2, 0), Err(Error::Pitch));
        assert_eq!(Layout::aligned_gray(usize::MAX, 1, 2), Err(Error::Overflow));
    }

    #[derive(Default)]
    struct TestController {
        ack: Option<Ticket>,
        requested: Option<(Ticket, Rect)>,
        reject: bool,
    }
    impl Controller for TestController {
        fn try_submit(&mut self, id: Ticket, frame: &[u8], layout: Layout, dirty: Rect) -> bool {
            assert_eq!(layout.bytes(Format::Gray8).unwrap(), frame.len());
            self.requested = Some((id, dirty));
            !self.reject
        }
        fn completed(&mut self) -> Option<Ticket> {
            self.ack.take()
        }
    }

    #[test]
    fn only_matching_completion_releases_staging() {
        let output = Layout::aligned_gray(2, 3, 4).unwrap();
        let storage = Box::leak(Box::new([7; 12]));
        let mut panel = Panel::new(TestController::default(), output, storage).unwrap();
        let a = gray(&[1, 2, 3, 4, 5, 6], 3, 2, 3);
        let b = gray(&[8; 6], 3, 2, 3);
        let r = Rect {
            x: 1,
            y: 1,
            width: 2,
            height: 1,
        };
        let first = panel.present(a, r, Rotation::R90).unwrap();
        assert_eq!(
            panel.controller.requested,
            Some((
                first,
                Rect {
                    x: 0,
                    y: 1,
                    width: 1,
                    height: 2
                }
            ))
        );
        assert_eq!(panel.poll(), Ok(None));
        assert_eq!(panel.present(b, r, Rotation::R90), Err(Error::Busy));
        assert_eq!(panel.buffer[4], 5);
        panel.controller.ack = Some(first);
        assert_eq!(panel.poll(), Ok(Some(first)));
        let second = panel.present(b, r, Rotation::R90).unwrap();
        assert_ne!(first, second);
        panel.controller.ack = Some(first);
        assert_eq!(panel.poll(), Err(Error::StaleAck));
        assert_eq!(panel.pending(), Some(second));
        assert_eq!(panel.present(a, r, Rotation::R90), Err(Error::Busy));
        assert_eq!(panel.buffer[4], 8);
        panel.controller.ack = Some(second);
        assert_eq!(panel.poll(), Ok(Some(second)));
        panel.controller.reject = true;
        assert_eq!(panel.present(a, r, Rotation::R90), Err(Error::Rejected));
        assert_eq!(panel.pending(), None);
        panel.sequence = u64::MAX;
        assert_eq!(panel.present(b, r, Rotation::R90), Err(Error::Exhausted));
    }
}
