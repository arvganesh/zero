//! Completion rules shared by Zero's two AO5 display simulators.
//! Both models latch the frame and the two LUT releases simultaneously.
//! An interrupt is only a wakeup. A timeout can substitute for a wakeup
//! when every expected latch is present and no other channel is active.

pub const WB_DONE: u32 = 32 + 172;
pub const RELEASE: u32 = 32 + 183;
pub const FRAME_DONE: u32 = 32 + 184;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Status {
    pub wb: u32,
    pub frame: u32,
    pub release: u32,
    pub release_hi: u32,
    /// Bitwise OR of the two LUT enable banks. Both must be idle.
    pub enabled: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Pending {
    Writeback,
    Scan,
    Frame,
    Release,
    Idle,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u32)]
pub enum Fault {
    Stale = 1,
    BadTicket,
    Geometry,
    Writeback,
    Timeout,
    BadStatus,
    UnexpectedIrq,
    ClearFailed,
    Restart,
    BadRequest,
}

impl Pending {
    pub fn expected(self) -> Status {
        Status {
            wb: u32::from(self == Self::Writeback),
            frame: u32::from(matches!(self, Self::Scan | Self::Frame)) << 1,
            release: if matches!(self, Self::Scan | Self::Release) {
                (1 << 2) | (1 << 3)
            } else {
                0
            },
            ..Status::default()
        }
    }

    /// None denotes expiry of the IRQ broker's deadline. Return the exact
    /// state that must remain after acknowledging the delivered source.
    pub fn advance(self, irq: Option<u32>, status: Status) -> Result<Self, Fault> {
        if self == Self::Idle {
            return Err(Fault::UnexpectedIrq);
        }
        if status != self.expected() {
            return Err(if irq.is_none() {
                Fault::Timeout
            } else {
                Fault::BadStatus
            });
        }
        match (self, irq) {
            (_, None)
            | (Self::Writeback, Some(WB_DONE))
            | (Self::Frame, Some(FRAME_DONE))
            | (Self::Release, Some(RELEASE)) => Ok(Self::Idle),
            (Self::Scan, Some(FRAME_DONE)) => Ok(Self::Release),
            (Self::Scan, Some(RELEASE)) => Ok(Self::Frame),
            _ => Err(Fault::UnexpectedIrq),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{Pending::*, *};

    #[test]
    fn exact_modeled_latches() {
        let clear = Status::default();
        assert_eq!(Idle.expected(), clear);
        assert_eq!(Writeback.expected(), Status { wb: 1, ..clear });
        assert_eq!(
            Scan.expected(),
            Status {
                frame: 2,
                release: 12,
                ..clear
            }
        );
        assert_eq!(Frame.expected(), Status { frame: 2, ..clear });
        assert_eq!(
            Release.expected(),
            Status {
                release: 12,
                ..clear
            }
        );
    }

    #[test]
    fn both_orders_and_lost_notifications() {
        assert_eq!(
            Writeback.advance(Some(WB_DONE), Writeback.expected()),
            Ok(Idle)
        );
        for (first, second, remaining) in
            [(RELEASE, FRAME_DONE, Frame), (FRAME_DONE, RELEASE, Release)]
        {
            assert_eq!(Scan.advance(Some(first), Scan.expected()), Ok(remaining));
            assert_eq!(
                remaining.advance(Some(second), remaining.expected()),
                Ok(Idle)
            );
            assert_eq!(
                remaining.advance(Some(first), remaining.expected()),
                Err(Fault::UnexpectedIrq)
            );
            assert_eq!(
                remaining.advance(Some(first), Scan.expected()),
                Err(Fault::BadStatus)
            );
        }
        for stage in [Writeback, Scan, Frame, Release] {
            assert_eq!(stage.advance(None, stage.expected()), Ok(Idle));
            assert_eq!(stage.advance(None, Idle.expected()), Err(Fault::Timeout));
        }
    }

    #[test]
    fn malformed_incomplete_or_stale_status_is_never_a_completion() {
        for (stage, id) in [
            (Writeback, WB_DONE),
            (Scan, RELEASE),
            (Scan, FRAME_DONE),
            (Frame, FRAME_DONE),
            (Release, RELEASE),
        ] {
            for bit in 0..32 {
                let s = stage.expected();
                let mask = 1 << bit;
                for bad in [
                    Status {
                        wb: s.wb ^ mask,
                        ..s
                    },
                    Status {
                        frame: s.frame ^ mask,
                        ..s
                    },
                    Status {
                        release: s.release ^ mask,
                        ..s
                    },
                    Status {
                        release_hi: mask,
                        ..s
                    },
                    Status { enabled: mask, ..s },
                ] {
                    assert!(stage.advance(Some(id), bad).is_err());
                    assert!(stage.advance(None, bad).is_err());
                }
            }
        }
        assert!(Idle.advance(None, Idle.expected()).is_err());
        assert!(Scan.advance(Some(WB_DONE), Scan.expected()).is_err());
        assert!(
            Writeback
                .advance(Some(FRAME_DONE), Writeback.expected())
                .is_err()
        );
    }
}
