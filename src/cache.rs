//! A bounded page window. The cache makes decisions, the caller owns the pixels.
//! The exact same state machine is used by the two ARM guests and the Wasm reader.
pub const MAX: usize = 21;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum Policy {
    Demand,
    Ahead,
    Adaptive,
    Symmetric,
    Directional,
    Smart,
}

impl Policy {
    pub const fn name(self) -> &'static str {
        match self {
            Self::Demand => "demand",
            Self::Ahead => "ahead",
            Self::Adaptive => "adaptive",
            Self::Symmetric => "symmetric",
            Self::Directional => "directional",
            Self::Smart => "smart",
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Stats {
    pub turns: u32,
    pub hits: u32,
    pub renders: u32,
    pub predicted: u32,
    pub used: u32,
    pub wasted: u32,
}

#[derive(Default, Clone, Copy)]
struct Entry {
    // Page numbers are one-based. Zero means empty.
    page: u32,
    speculative: bool,
}

pub struct Window {
    entries: [Entry; MAX],
    pub stats: Stats,
    slots: usize,
    policy: Policy,
    pages: u32,
    current: u32,
    stride: i32,
    forecast: i32,
    streak: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Turn {
    pub slot: usize,
    pub hit: bool,
}

impl Window {
    pub const fn new(slots: usize, policy: Policy, pages: u32) -> Self {
        assert!(slots >= 3 && slots <= MAX && slots % 2 == 1);
        assert!(pages > 0 && pages < i32::MAX as u32);
        Self {
            entries: [Entry {
                page: 0,
                speculative: false,
            }; MAX],
            stats: Stats {
                turns: 0,
                hits: 0,
                renders: 0,
                predicted: 0,
                used: 0,
                wasted: 0,
            },
            slots,
            policy,
            pages,
            current: 0,
            stride: 0,
            forecast: 1,
            streak: 0,
        }
    }

    pub fn resident(&self, slot: usize) -> (u32, bool) {
        if slot >= self.slots {
            return (0, false);
        }
        let e = self.entries[slot];
        (e.page, e.speculative)
    }

    pub fn pending(&self) -> u32 {
        self.entries[..self.slots]
            .iter()
            .filter(|e| e.speculative)
            .count() as u32
    }

    /// Keep the warm pages, but charge only work originating after this call.
    pub fn reset_stats(&mut self) {
        self.stats = Stats::default();
        for entry in &mut self.entries {
            entry.speculative = false;
        }
    }

    fn replace(&mut self, page: u32, speculative: bool) -> usize {
        let slot = page as usize % self.slots;
        let old = self.entries[slot];
        self.stats.wasted += u32::from(old.speculative);
        self.stats.renders += 1;
        self.stats.predicted += u32::from(speculative);
        self.entries[slot] = Entry { page, speculative };
        slot
    }

    /// The caller must fill a new buffer before handing it off. Never reuse a
    /// slot until the previous synchronous display acknowledgement has arrived.
    pub fn turn(&mut self, page: u32) -> Turn {
        assert!((1..=self.pages).contains(&page));
        let delta = page as i32 - self.current as i32;
        let step = if self.current != 0 && delta.abs() == 1 {
            delta
        } else {
            0
        };
        let sustained = self.streak >= 2;
        self.streak = if step == 0 {
            0
        } else if step == self.stride {
            self.streak.saturating_add(1)
        } else {
            1
        };
        // Keep the previous direction through one jump following a sustained
        // run. A second jump without intervening sequential input disables it.
        self.forecast = if self.current == 0 {
            1
        } else if step != 0 {
            step
        } else if sustained {
            self.stride
        } else {
            0
        };
        self.stride = step;
        self.current = page;
        self.stats.turns += 1;
        let slot = page as usize % self.slots;
        let hit = self.entries[slot].page == page;
        if hit {
            self.stats.hits += 1;
            self.stats.used += u32::from(self.entries[slot].speculative);
            self.entries[slot].speculative = false;
        } else {
            self.replace(page, false);
        }
        Turn { slot, hit }
    }

    /// Query without mutating. A queued prefetch can be abandoned between pages.
    pub fn candidate(&self) -> Option<u32> {
        if self.current == 0 {
            return None;
        }
        let direction = if self.policy == Policy::Smart {
            self.forecast
        } else if self.stride < 0 {
            -1
        } else {
            1
        };
        let (forward, back) = match self.policy {
            Policy::Demand => return None,
            Policy::Ahead => {
                return (self.current < self.pages)
                    .then_some(self.current + 1)
                    .filter(|&p| self.missing(p));
            }
            // One prediction after a unit step. A chapter jump suspends speculation.
            Policy::Adaptive if self.streak == 0 => return None,
            Policy::Adaptive => (1, 0),
            Policy::Smart if self.forecast == 0 => return None,
            Policy::Smart => (1, 0),
            Policy::Symmetric => (self.slots / 2, self.slots / 2),
            // Ease into a larger lead. Recent pages naturally remain in the ring.
            Policy::Directional if self.streak == 0 => return None,
            Policy::Directional => (self.streak.min((self.slots - 1) * 2 / 3), 0),
        };
        for (sign, count) in [(direction, forward), (-direction, back)] {
            for offset in 1..=count {
                if let Some(p) = self.current.checked_add_signed(sign * offset as i32)
                    && p != 0
                    && p <= self.pages
                    && self.missing(p)
                {
                    return Some(p);
                }
            }
        }
        None
    }

    fn missing(&self, page: u32) -> bool {
        self.entries[page as usize % self.slots].page != page
    }

    /// Reserve one speculative buffer for immediate, synchronous rendering.
    pub fn prefetch(&mut self) -> Option<(usize, u32)> {
        let page = self.candidate()?;
        Some((self.replace(page, true), page))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn smart_carries_direction_over_one_jump_only() {
        let mut w = Window::new(7, Policy::Smart, 100);
        for p in [1, 2, 3, 39] {
            w.turn(p);
        }
        assert_eq!(w.candidate(), Some(40));
        w.turn(75);
        assert_eq!(w.candidate(), None);
        for p in [74, 73, 45] {
            w.turn(p);
        }
        assert_eq!(w.candidate(), Some(44));
    }

    #[test]
    fn boundaries_and_jumps() {
        let mut w = Window::new(7, Policy::Adaptive, 100);
        w.turn(1);
        assert_eq!(w.prefetch(), None);
        w.turn(2);
        assert_eq!(w.prefetch(), Some((3, 3)));
        assert!(w.turn(3).hit);
        w.turn(100);
        assert_eq!(w.prefetch(), None);
        w.turn(99);
        assert_eq!(w.candidate(), Some(98));
        assert_eq!(w.stats.used, 1);
    }

    #[test]
    fn symmetric_ring_only_renders_one_new_page() {
        let mut w = Window::new(7, Policy::Symmetric, 200);
        w.turn(42);
        while w.prefetch().is_some() {}
        assert_eq!(w.stats.renders, 7);
        assert!(w.turn(43).hit);
        assert_eq!(w.prefetch(), Some((46 % 7, 46)));
        assert_eq!(w.candidate(), None);
        assert_eq!(w.stats.renders, 8);
    }

    #[test]
    fn exhaustive_window_invariants() {
        for slots in (3..=MAX).step_by(2) {
            for policy in [
                Policy::Demand,
                Policy::Ahead,
                Policy::Adaptive,
                Policy::Directional,
                Policy::Symmetric,
                Policy::Smart,
            ] {
                for pages in [1, 2, 9, 137] {
                    let mut w = Window::new(slots, policy, pages);
                    let mut seed = 71u32;
                    for i in 0..1000 {
                        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                        let p = if i % 8 < 4 {
                            1 + i % pages
                        } else {
                            1 + seed % pages
                        };
                        let t = w.turn(p);
                        for n in 0..=slots {
                            let Some((s, q)) = w.prefetch() else { break };
                            assert!(n < slots && (1..=pages).contains(&q) && s != t.slot);
                        }
                        assert_eq!(w.resident(t.slot), (p, false));
                        let s = w.stats;
                        assert_eq!(s.predicted, s.used + s.wasted + w.pending());
                        assert_eq!(s.renders, s.turns - s.hits + s.predicted);
                    }
                }
            }
        }
    }
}
