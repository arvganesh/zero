//! One RX and one TX descriptor for Ethernet frames without FCS.
//! A transport supplies RX frames via inject() and drains TX via take_tx().
use smoltcp::{
    phy::{self, Device, DeviceCapabilities, Medium},
    time::Instant,
};

pub const FRAME_SIZE: usize = 1514;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    FrameSize,
    Busy,
}

pub struct Frame {
    bytes: [u8; FRAME_SIZE],
    len: usize,
}

impl Frame {
    pub fn bytes(&self) -> &[u8] {
        &self.bytes[..self.len]
    }
}

impl phy::RxToken for Frame {
    fn consume<R, F: FnOnce(&[u8]) -> R>(self, read: F) -> R {
        read(self.bytes())
    }
}

pub struct Transmit<'a>(&'a mut Option<Frame>);

impl phy::TxToken for Transmit<'_> {
    fn consume<R, F: FnOnce(&mut [u8]) -> R>(self, len: usize, write: F) -> R {
        // smoltcp respects the device MTU. Token ownership reserves this slot.
        let mut frame = Frame {
            bytes: [0; FRAME_SIZE],
            len,
        };
        let result = write(&mut frame.bytes[..len]);
        *self.0 = Some(frame);
        result
    }
}

#[derive(Default)]
pub struct Port {
    rx: Option<Frame>,
    tx: Option<Frame>,
}

impl Port {
    /// Accept a single untagged Ethernet frame. Retry after polling on Busy.
    pub fn inject(&mut self, bytes: &[u8]) -> Result<(), Error> {
        if !(14..=FRAME_SIZE).contains(&bytes.len()) {
            return Err(Error::FrameSize);
        }
        if self.rx.is_some() {
            return Err(Error::Busy);
        }
        let mut frame = Frame {
            bytes: [0; FRAME_SIZE],
            len: bytes.len(),
        };
        frame.bytes[..bytes.len()].copy_from_slice(bytes);
        self.rx = Some(frame);
        Ok(())
    }

    pub fn take_tx(&mut self) -> Option<Frame> {
        self.tx.take()
    }

    pub fn can_accept(&self) -> bool {
        self.rx.is_none()
    }
}

impl Device for Port {
    type RxToken<'a> = Frame;
    type TxToken<'a> = Transmit<'a>;

    fn receive(&mut self, _: Instant) -> Option<(Frame, Transmit<'_>)> {
        if self.tx.is_some() {
            return None;
        }
        Some((self.rx.take()?, Transmit(&mut self.tx)))
    }

    fn transmit(&mut self, _: Instant) -> Option<Transmit<'_>> {
        self.tx.is_none().then_some(Transmit(&mut self.tx))
    }

    fn capabilities(&self) -> DeviceCapabilities {
        let mut caps = DeviceCapabilities::default();
        caps.medium = Medium::Ethernet;
        caps.max_transmission_unit = FRAME_SIZE;
        caps.max_burst_size = Some(1);
        caps
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use smoltcp::phy::{RxToken, TxToken};

    #[test]
    fn full_tx_reserves_rx_until_reply_can_be_sent() {
        let mut port = Port::default();
        let now = Instant::from_millis(0);
        port.inject(&[1; FRAME_SIZE]).unwrap();
        assert_eq!(port.inject(&[2; 14]), Err(Error::Busy));
        port.transmit(now).unwrap().consume(14, |b| b.fill(3));
        assert!(port.transmit(now).is_none());
        assert!(port.receive(now).is_none());
        assert_eq!(port.take_tx().unwrap().bytes(), &[3; 14]);
        let (rx, tx) = port.receive(now).unwrap();
        rx.consume(|b| assert_eq!(b, &[1; FRAME_SIZE]));
        tx.consume(14, |b| b.fill(4));
        assert_eq!(port.take_tx().unwrap().bytes(), &[4; 14]);
        assert!(port.can_accept());
    }

    #[test]
    fn rejects_invalid_sizes_without_consuming_a_slot() {
        let mut port = Port::default();
        assert_eq!(port.inject(&[0; 13]), Err(Error::FrameSize));
        assert_eq!(port.inject(&[0; FRAME_SIZE + 1]), Err(Error::FrameSize));
        port.inject(&[0; 14]).unwrap();
    }
}
