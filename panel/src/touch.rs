//! Convert a single contact reported by an input driver to a visible pixel.
//! Supply the driver's inclusive axis limits after its calibration and inversion.
//! No board-specific ranges, orientation or touch controller are assumed.

use crate::{Error, Rotation};

/// Inclusive bounds for one reported input axis. Negative minima are valid.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AxisRange {
    pub min: i32,
    pub max: i32,
}

impl AxisRange {
    // TouchMap::new establishes max > min and a nonzero pixel count.
    fn scale(self, value: i32, pixels: usize) -> Result<usize, Error> {
        if !(self.min..=self.max).contains(&value) {
            return Err(Error::Region);
        }
        let distance = u128::from(value.abs_diff(self.min));
        let span = u128::from(self.max.abs_diff(self.min));
        // Map both endpoints exactly. Round intermediates to the nearest
        // pixel, with half steps rounded up before any rotation.
        let numerator = distance
            .checked_mul((pixels - 1) as u128)
            .and_then(|v| v.checked_add(span / 2))
            .ok_or(Error::Overflow)?;
        usize::try_from(numerator / span).map_err(|_| Error::Overflow)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TouchMap {
    x: AxisRange,
    y: AxisRange,
    width: usize,
    height: usize,
    rotation: Rotation,
}

impl TouchMap {
    /// Width and height are the final visible dimensions, excluding padding.
    /// Rotation is the verified clockwise correction from reported coordinates
    /// to the target surface. Do not repeat transforms applied by the driver.
    pub fn new(
        x: AxisRange,
        y: AxisRange,
        width: usize,
        height: usize,
        rotation: Rotation,
    ) -> Result<Self, Error> {
        if x.min >= x.max || y.min >= y.max || width == 0 || height == 0 {
            return Err(Error::Geometry);
        }
        width.checked_mul(height).ok_or(Error::Overflow)?;
        Ok(Self {
            x,
            y,
            width,
            height,
            rotation,
        })
    }

    /// Return top-left-origin coordinates. An invalid sample yields
    /// `Error::Region` instead of producing a false tap at the screen edge.
    pub fn map(&self, x: i32, y: i32) -> Result<(usize, usize), Error> {
        let (w, h) = (self.width, self.height);
        let (nx, ny) = match self.rotation {
            Rotation::R0 | Rotation::R180 => (w, h),
            Rotation::R90 | Rotation::R270 => (h, w),
        };
        let x = self.x.scale(x, nx)?;
        let y = self.y.scale(y, ny)?;
        // Each coordinate lies in 0..its_axis_extent after scaling.
        Ok(match self.rotation {
            Rotation::R0 => (x, y),
            Rotation::R90 => (w - 1 - y, x),
            Rotation::R180 => (w - 1 - x, h - 1 - y),
            Rotation::R270 => (y, h - 1 - x),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const X: AxisRange = AxisRange { min: -50, max: 150 };
    const Y: AxisRange = AxisRange {
        min: 200,
        max: 1200,
    };

    #[test]
    fn maps_independent_ranges_and_rounds_before_rotation() {
        let map = TouchMap::new(X, Y, 8, 5, Rotation::R0).unwrap();
        assert_eq!(map.map(-50, 200), Ok((0, 0)));
        assert_eq!(map.map(150, 1200), Ok((7, 4)));
        assert_eq!(map.map(50, 450), Ok((4, 1)));
        assert_eq!(map.map(49, 950), Ok((3, 3)));
    }

    #[test]
    fn invalid_samples_never_become_edge_taps() {
        for rot in [Rotation::R0, Rotation::R90, Rotation::R180, Rotation::R270] {
            let map = TouchMap::new(X, Y, 7, 4, rot).unwrap();
            for (x, y) in [(-51, 200), (151, 700), (0, 199), (100, 1201)] {
                assert_eq!(map.map(x, y), Err(Error::Region));
            }
        }
    }

    #[test]
    fn all_rotations_agree_with_the_blitter_at_every_pixel() {
        use crate::{Format, Layout, Source, blit};
        let pixels = [1, 2, 3, 4, 5, 6];
        let input = Layout::aligned_gray(3, 2, 1).unwrap();
        let source = Source {
            pixels: &pixels,
            layout: input,
            format: Format::Gray8,
        };
        for (rot, w, h) in [
            (Rotation::R0, 3, 2),
            (Rotation::R90, 2, 3),
            (Rotation::R180, 3, 2),
            (Rotation::R270, 2, 3),
        ] {
            let layout = Layout::aligned_gray(w, h, 4).unwrap();
            let mut frame = [0; 12];
            blit(source, &mut frame, layout, input.full(), rot).unwrap();
            let map = TouchMap::new(X, Y, w, h, rot).unwrap();
            for (i, expected) in pixels.iter().enumerate() {
                let (x, y) = map
                    .map(X.min + 100 * (i as i32 % 3), Y.min + 1000 * (i as i32 / 3))
                    .unwrap();
                assert!(x < w && y < h);
                assert_eq!(frame[y * layout.pitch + x], *expected);
            }
        }
    }

    #[test]
    fn rejects_degenerate_ranges_and_unaddressable_surfaces() {
        let flat = AxisRange { min: -1, max: -1 };
        let reversed = AxisRange { min: 12, max: 5 };
        for (x, y, w, h) in [
            (flat, Y, 1, 1),
            (X, reversed, 2, 3),
            (X, Y, 0, 1),
            (X, Y, 1, 0),
        ] {
            assert_eq!(
                TouchMap::new(x, y, w, h, Rotation::R0),
                Err(Error::Geometry)
            );
        }
        assert_eq!(
            TouchMap::new(X, Y, usize::MAX, 2, Rotation::R0),
            Err(Error::Overflow)
        );
    }

    #[test]
    fn signed_extremes_and_one_pixel_axes_are_well_defined() {
        let all = AxisRange {
            min: i32::MIN,
            max: i32::MAX,
        };
        let map = TouchMap::new(all, all, usize::MAX, 1, Rotation::R90).unwrap();
        assert_eq!(map.map(i32::MAX, i32::MIN), Ok((usize::MAX - 1, 0)));
        assert_eq!(map.map(i32::MIN, i32::MAX), Ok((0, 0)));
        let tiny = TouchMap::new(all, all, 1, 1, Rotation::R180).unwrap();
        assert_eq!(tiny.map(0, -1), Ok((0, 0)));
    }
}
