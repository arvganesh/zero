//! One Bluetooth HCI Read Local Version Information transaction.
//! Expects a dedicated H4 event stream with one outstanding command.
//! The caller supplies monotonic milliseconds and transport I/O.

/// H4 command, informational group 0x04, command 0x001, no parameters.
pub const READ_VERSION: [u8; 4] = [0x01, 0x01, 0x10, 0x00];

#[derive(Debug, PartialEq, Eq)]
pub struct Version {
    pub hci_version: u8,
    pub hci_revision: u16,
    pub lmp_version: u8,
    pub manufacturer: u16,
    pub lmp_subversion: u16,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Timeout,
    UnexpectedPacket,
    Malformed,
    Controller(u8),
    Finished,
}

pub struct VersionRequest {
    deadline_ms: u64,
    event: [u8; 258], // H4 type, event, parameter length, 0..255 parameters
    used: usize,
    finished: bool,
}

impl VersionRequest {
    /// Start when sending READ_VERSION. Unrelated events never extend this deadline.
    pub fn new(deadline_ms: u64) -> Self {
        Self {
            deadline_ms,
            event: [0; 258],
            used: 0,
            finished: false,
        }
    }

    /// Supply one byte, or None on an idle timer tick. Stop on completion or error.
    pub fn poll(&mut self, now_ms: u64, byte: Option<u8>) -> Result<Option<Version>, Error> {
        if self.finished {
            return Err(Error::Finished);
        }
        let result = if now_ms >= self.deadline_ms {
            Err(Error::Timeout)
        } else if let Some(byte) = byte {
            self.push(byte)
        } else {
            Ok(None)
        };
        self.finished = !matches!(result, Ok(None));
        result
    }

    fn push(&mut self, byte: u8) -> Result<Option<Version>, Error> {
        if self.used == 0 && byte != 0x04 {
            return Err(Error::UnexpectedPacket);
        }
        self.event[self.used] = byte;
        self.used += 1;
        if self.used < 3 || self.used < 3 + self.event[2] as usize {
            return Ok(None);
        }
        let params = &self.event[3..self.used];
        self.used = 0;
        match (self.event[1], params) {
            // Command Status has status, credits, opcode. A success still
            // requires a complete response before exposing a version.
            (0x0f, [status, _, lo, hi]) => {
                if [*lo, *hi] == READ_VERSION[1..3] && *status != 0 {
                    return Err(Error::Controller(*status));
                }
                Ok(None)
            }
            // Command Complete has credits, opcode, return parameters.
            (0x0e, [_, lo, hi, rest @ ..]) => {
                if [*lo, *hi] != READ_VERSION[1..3] {
                    return Ok(None);
                }
                match rest {
                    [status, ..] if *status != 0 => Err(Error::Controller(*status)),
                    [0, hci, r0, r1, lmp, m0, m1, s0, s1] => Ok(Some(Version {
                        hci_version: *hci,
                        hci_revision: u16::from_le_bytes([*r0, *r1]),
                        lmp_version: *lmp,
                        manufacturer: u16::from_le_bytes([*m0, *m1]),
                        lmp_subversion: u16::from_le_bytes([*s0, *s1]),
                    })),
                    _ => Err(Error::Malformed),
                }
            }
            (0x0e | 0x0f, _) => Err(Error::Malformed),
            _ => Ok(None),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const COMPLETE: [u8; 15] = [4, 14, 12, 1, 1, 16, 0, 9, 52, 18, 8, 2, 1, 120, 86];

    fn feed(req: &mut VersionRequest, bytes: &[u8]) -> Result<Option<Version>, Error> {
        for &byte in bytes {
            if let Some(version) = req.poll(1, Some(byte))? {
                return Ok(Some(version));
            }
        }
        Ok(None)
    }

    #[test]
    fn fragmented_version_after_other_events() {
        let mut req = VersionRequest::new(20);
        let mut unrelated = [0; 258];
        unrelated[..3].copy_from_slice(&[4, 255, 255]);
        assert_eq!(feed(&mut req, &unrelated), Ok(None));
        assert_eq!(feed(&mut req, &[4, 14, 4, 1, 2, 16, 0]), Ok(None));
        assert_eq!(feed(&mut req, &COMPLETE[..14]), Ok(None));
        assert_eq!(req.poll(2, None), Ok(None));
        assert_eq!(
            req.poll(3, Some(COMPLETE[14])),
            Ok(Some(Version {
                hci_version: 9,
                hci_revision: 0x1234,
                lmp_version: 8,
                manufacturer: 0x0102,
                lmp_subversion: 0x5678,
            }))
        );
        assert_eq!(req.poll(4, None), Err(Error::Finished));
    }

    #[test]
    fn idle_partial_and_late_events_expire() {
        for split in 0..COMPLETE.len() {
            let mut req = VersionRequest::new(10);
            assert_eq!(feed(&mut req, &COMPLETE[..split]), Ok(None));
            assert_eq!(req.poll(10, Some(COMPLETE[split])), Err(Error::Timeout));
            assert_eq!(req.poll(11, None), Err(Error::Finished));
        }
        assert_eq!(VersionRequest::new(5).poll(5, None), Err(Error::Timeout));
    }

    #[test]
    fn fails_closed_on_malformed_input_or_controller_error() {
        for (bytes, error) in [
            (&[2][..], Error::UnexpectedPacket),
            (&[4, 14, 0], Error::Malformed),
            (&[4, 14, 4, 1, 1, 16, 0], Error::Malformed),
            (&[4, 14, 4, 1, 1, 16, 1], Error::Controller(1)),
            (&[4, 15, 4, 12, 1, 1, 16], Error::Controller(12)),
        ] {
            let mut req = VersionRequest::new(2);
            assert_eq!(feed(&mut req, bytes), Err(error));
            assert_eq!(req.poll(1, None), Err(Error::Finished));
        }
    }
}
