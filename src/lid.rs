//! Hall policy for the isolated Bellatrix4 experiment. The archived AO5
//! driver treats high as closed. Do not infer physical wake capability.
const SECOND: u32 = 13_000_000;
const NORMAL: u32 = SECOND / 4;
const RECENT: u32 = 3 * SECOND;

// Zero is the input service's initial state. No GPIO sample has been
// consumed and no event has been published.
#[derive(Default)]
pub struct Lid {
    high: bool,
    closed: bool,
    opened: bool,
    last_open: u64,
    since: u64,
    delay: u32,
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Action {
    CancelContact,
    Close,
    Open,
    Wait(u32),
}

impl Lid {
    pub fn covered(&self) -> bool {
        self.high
    }

    /// Both the idle wait and the Hall delay are in virtual counter ticks.
    /// A zero wait is indefinite. Repeated readings never defer a deadline.
    pub fn sample(&mut self, high: bool, now: u64, wait: u32) -> Action {
        if self.high != high {
            self.high = high;
            if high {
                self.since = now;
                self.delay = if self.opened && now.wrapping_sub(self.last_open) < u64::from(RECENT)
                {
                    RECENT
                } else {
                    NORMAL
                };
                return Action::CancelContact;
            }
            self.opened = true;
            self.last_open = now;
            if core::mem::take(&mut self.closed) {
                return Action::Open;
            }
        }
        if self.high && !self.closed {
            let elapsed = now.wrapping_sub(self.since);
            if elapsed >= u64::from(self.delay) {
                self.closed = true;
                return Action::Close;
            }
            let left = self.delay - elapsed as u32;
            return Action::Wait(if wait == 0 { left } else { left.min(wait) });
        }
        Action::Wait(wait)
    }
}

#[cfg(test)]
mod tests {
    use super::{Action::*, *};

    #[test]
    fn initial_level_and_stable_edges() {
        let mut lid = Lid::default();
        assert_eq!(lid.sample(true, 0, 0), CancelContact);
        assert!(lid.covered());
        assert_eq!(lid.sample(true, 1, 0), Wait(NORMAL - 1));
        assert_eq!(lid.sample(true, 2, 50), Wait(50));
        assert_eq!(lid.sample(true, NORMAL as u64, 0), Close);
        assert_eq!(lid.sample(true, SECOND as u64, 0), Wait(0));
        assert_eq!(lid.sample(false, SECOND as u64, 0), Open);
        assert_eq!(lid.sample(false, SECOND as u64 + 1, 100), Wait(100));
        assert!(!lid.covered());
    }

    #[test]
    fn bounce_cancels_close_and_lengthens_next_delay() {
        let mut lid = Lid::default();
        assert_eq!(lid.sample(false, 0, 0), Wait(0));
        assert_eq!(lid.sample(true, 20, 0), CancelContact);
        assert_eq!(lid.sample(false, 21, 0), Wait(0));
        assert_eq!(lid.sample(true, 25, 0), CancelContact);
        assert_eq!(lid.sample(true, 26, 0), Wait(RECENT - 1));
        assert_eq!(lid.sample(true, 25 + RECENT as u64, 0), Close);
        assert_eq!(lid.sample(false, 26 + RECENT as u64, 0), Open);
        let later = 26 + 2 * RECENT as u64;
        assert_eq!(lid.sample(true, later, 0), CancelContact);
        assert_eq!(lid.sample(true, later + 1, 0), Wait(NORMAL - 1));
    }

    #[test]
    fn cancellation_wins_at_the_deadline_and_counter_wraps() {
        let mut lid = Lid::default();
        lid.sample(true, u64::MAX - 10, 0);
        assert_eq!(lid.sample(true, 0, 0), Wait(NORMAL - 11));
        assert_eq!(lid.sample(false, NORMAL as u64 - 11, 0), Wait(0));
        assert_eq!(lid.sample(false, RECENT as u64, 0), Wait(0));
    }
}
