//! Bus addresses for one complete simulated AO5 panel submission.
//! Only the driver selects a model. Frame tickets never carry addresses.

pub const STAGING: usize = crate::RAM_BASE + 0x0100_0000;
const OUTPUT: usize = crate::RAM_BASE + 0x0140_0000;
const WORK: usize = 0x44d0_0000;
const BYTES: usize = 1272 * 1696;
const _: () = assert!(STAGING + BYTES <= OUTPUT && OUTPUT + BYTES <= crate::RAM_BASE + 0x0180_0000);
const _: () = assert!(WORK + 4 * BYTES <= 0x4560_0000);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Model {
    Direct,
    Translated,
    Bellatrix,
}

/// A device address has no conversion to a CPU pointer. A whole transfer
/// must fit its assigned window and the controller's 32-bit address fields.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DeviceAddress(u32);

impl DeviceAddress {
    pub const fn register(self) -> u32 {
        self.0
    }
}

#[derive(Clone, Copy)]
struct Window {
    physical: usize,
    bus: u64,
    size: usize,
}

impl Window {
    fn address(self, physical: usize, len: usize) -> Option<DeviceAddress> {
        let offset = physical.checked_sub(self.physical)?;
        if len == 0 || offset.checked_add(len)? > self.size || physical.checked_add(len).is_none() {
            return None;
        }
        let start = self.bus.checked_add(offset as u64)?;
        let last = start.checked_add((len - 1) as u64)?;
        if last > u32::MAX as u64 || !start.is_multiple_of(4) {
            return None;
        }
        Some(DeviceAddress(start as u32))
    }

    fn overlaps(self, other: Self) -> bool {
        let a = self.bus..self.bus.saturating_add(self.size as u64);
        let b = other.bus..other.bus.saturating_add(other.size as u64);
        a.start < b.end && b.start < a.end
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Transfer {
    pub source: DeviceAddress,
    pub work: [DeviceAddress; 2],
    pub output: Option<DeviceAddress>,
}

impl Transfer {
    pub fn for_model(model: Model) -> Option<Self> {
        let translated = model == Model::Translated;
        let mdp = model == Model::Bellatrix;
        let image = Window {
            physical: STAGING,
            bus: if translated {
                0x8800_0000
            } else {
                STAGING as u64
            },
            size: BYTES,
        };
        let work = Window {
            physical: WORK,
            bus: if translated { 0x9000_0000 } else { WORK as u64 },
            size: if mdp { 2 * BYTES } else { 4 * BYTES },
        };
        let output = mdp.then_some(Window {
            physical: OUTPUT,
            bus: OUTPUT as u64,
            size: BYTES,
        });
        Self::checked(image, work, output)
    }

    fn checked(image: Window, work: Window, output: Option<Window>) -> Option<Self> {
        let stride = if output.is_some() { BYTES } else { 2 * BYTES };
        if image.overlaps(work) || output.is_some_and(|w| w.overlaps(image) || w.overlaps(work)) {
            return None;
        }
        Some(Self {
            source: image.address(STAGING, BYTES)?,
            work: [
                work.address(WORK, stride)?,
                work.address(WORK + stride, stride)?,
            ],
            output: match output {
                Some(w) => Some(w.address(OUTPUT, BYTES)?),
                None => None,
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distinct_controller_domains_and_plane_strides() {
        for (model, source, work, stride, output) in [
            (Model::Direct, STAGING, WORK, 2 * BYTES, None),
            (Model::Translated, 0x8800_0000, 0x9000_0000, 2 * BYTES, None),
            (Model::Bellatrix, STAGING, WORK, BYTES, Some(OUTPUT)),
        ] {
            let plan = Transfer::for_model(model).unwrap();
            assert_eq!(plan.source.register() as usize, source);
            assert_eq!(plan.work[0].register() as usize, work);
            assert_eq!(plan.work[1].register() as usize, work + stride);
            assert_eq!(plan.output.map(|a| a.register() as usize), output);
        }
    }

    #[test]
    fn complete_span_must_fit_without_narrowing() {
        let w = Window {
            physical: 4096,
            bus: 0xffff_f000,
            size: 8192,
        };
        assert_eq!(w.address(4096, 4096).unwrap().register(), 0xffff_f000);
        assert_eq!(w.address(8188, 4).unwrap().register(), 0xffff_fffc);
        for (addr, len) in [
            (4095, 1),
            (4096, 0),
            (4097, 4),
            (4096, 4097),
            (8192, 4),
            (4100, usize::MAX),
            (usize::MAX, 2),
        ] {
            assert_eq!(w.address(addr, len), None);
        }
        let high = Window {
            bus: u64::MAX - 3,
            ..w
        };
        assert_eq!(high.address(4096, 5), None);
        assert_eq!(high.address(4100, 1), None);
    }

    #[test]
    fn no_aliases_or_short_final_plane() {
        let image = Window {
            physical: STAGING,
            bus: 0x8800_0000,
            size: BYTES,
        };
        let work = Window {
            physical: WORK,
            bus: 0x9000_0000,
            size: 4 * BYTES,
        };
        for bad in [
            Window {
                size: work.size - 1,
                ..work
            },
            Window {
                bus: image.bus + BYTES as u64 - 4,
                ..work
            },
            Window {
                bus: 0xffc0_0000,
                ..work
            },
        ] {
            assert!(Transfer::checked(image, bad, None).is_none());
        }
        assert!(
            Transfer::checked(
                image,
                work,
                Some(Window {
                    physical: OUTPUT,
                    ..image
                })
            )
            .is_none()
        );
        let adjacent = Window {
            bus: image.bus + BYTES as u64,
            ..work
        };
        assert!(Transfer::checked(image, adjacent, None).is_some());
    }
}
