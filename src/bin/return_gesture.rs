//! A single, fresh contact must begin and end on Restart. Never infer
//! confirmation from a key, wake, drag or the release that opened the sheet.
#[derive(Debug, Eq, PartialEq)]
pub(super) enum Decision {
    Wait,
    Cancel,
    Quit,
    Restart,
}

pub(super) const LEFT: usize = 662;
pub(super) const TOP: usize = 955;
pub(super) const WIDTH: usize = 394;
pub(super) const HEIGHT: usize = 106;

#[derive(Default)]
pub(super) struct Gesture {
    start: Option<(usize, usize)>,
}

impl Gesture {
    pub(super) fn input(&mut self, event: u32) -> Decision {
        use Decision::*;
        if event == u32::from(b'q') {
            return Quit;
        }
        let x = (event & 4095) as usize;
        let y = ((event >> 12) & 4095) as usize;
        if !(LEFT..LEFT + WIDTH).contains(&x) || !(TOP..TOP + HEIGHT).contains(&y) {
            return Cancel;
        }
        match (event >> 24, self.start) {
            (0x80, None) => {
                self.start = Some((x, y));
                Wait
            }
            (phase @ (0x81 | 0x82), Some((a, b))) if a.abs_diff(x) <= 48 && b.abs_diff(y) <= 48 => {
                if phase == 0x81 {
                    self.start = None;
                    Restart
                } else {
                    Wait
                }
            }
            _ => Cancel,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{Decision::*, *};
    const DOWN: u32 = 0x8000_0000 | (1000 << 12) | 840;
    const UP: u32 = DOWN | 1 << 24;
    const MOVE: u32 = DOWN | 2 << 24;

    #[test]
    fn new_contact_on_restart() {
        let mut g = Gesture::default();
        assert_eq!(g.input(DOWN), Wait);
        assert_eq!(g.input(MOVE + 48), Wait);
        assert_eq!(g.input(UP), Restart);
        assert_eq!(g.input(UP), Cancel);
    }

    #[test]
    fn borders_are_exact() {
        for x in [LEFT - 1, LEFT, LEFT + WIDTH - 1, LEFT + WIDTH] {
            for y in [TOP - 1, TOP, TOP + HEIGHT - 1, TOP + HEIGHT] {
                let point = (x | y << 12) as u32;
                let inside = (662..1056).contains(&x) && (955..1061).contains(&y);
                let mut g = Gesture::default();
                assert_eq!(
                    g.input(0x8000_0000 | point),
                    if inside { Wait } else { Cancel }
                );
                assert_eq!(
                    g.input(0x8100_0000 | point),
                    if inside { Restart } else { Cancel }
                );
            }
        }
    }

    #[test]
    fn no_confirmation_from_invalid_or_interrupted_gestures() {
        for bad in [
            DOWN,
            MOVE + 49,
            UP - 49,
            UP + (49 << 12),
            0x8300_0000,
            u32::MAX,
            DOWN | (4 << 24),
            0x8000_0000 | (830 << 12) | 704,
        ] {
            let mut g = Gesture::default();
            assert_eq!(g.input(DOWN), Wait);
            assert_eq!(g.input(bad), Cancel);
        }
        for event in [MOVE, UP, UP | (4 << 24), 0x8300_0000] {
            assert_eq!(Gesture::default().input(event), Cancel);
        }
        for byte in 0..=255 {
            assert_eq!(
                Gesture::default().input(byte),
                if byte == u32::from(b'q') {
                    Quit
                } else {
                    Cancel
                }
            );
        }
    }
}
