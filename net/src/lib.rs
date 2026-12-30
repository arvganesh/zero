#![no_std]
#![forbid(unsafe_code)]
//! Offline Ethernet catalog exchange and Bluetooth H4 version transaction.

pub mod bluetooth;
pub mod ethernet;

use ethernet::Port;
use smoltcp::{
    iface::{Config, Interface, SocketSet},
    socket::tcp,
    time::Instant,
    wire::{EthernetAddress, HardwareAddress, IpAddress, IpCidr},
};

const WINDOW: usize = 96;
const GET: &[u8] = b"GET /catalog.json HTTP/1.0\r\nAccept: application/opds+json\r\n\r\n";
const FIXTURE: &[u8] = br#"{"metadata":{"title":"Zero"},"publications":[{"metadata":{"title":"The Crossing"},"links":[{"rel":"http://opds-spec.org/acquisition","href":"books/crossing.epub","type":"application/epub+zip"}]}]}"#;
const HEADER: &str = "HTTP/1.0 200 OK\r\nContent-Type: application/opds+json\r\nContent-Length: ";
const MAX_REPLY: usize = HEADER.len() + 7 + MAX_CATALOG;

/// Upper bound on the body accepted by this demonstration.
pub const MAX_CATALOG: usize = 512;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Socket,
    Timeout,
    UnexpectedRequest,
    BadResponse,
    Capacity,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Receipt<'a> {
    pub catalog: &'a str,
    pub packets: usize,
}

#[derive(Default)]
struct Link {
    packets: usize,
    drop_packets: bool,
    #[cfg(test)]
    arp: usize,
    #[cfg(test)]
    disconnect_after_first_read: bool,
}

impl Link {
    fn relay(&mut self, from: &mut Port, to: &mut Port) -> Result<(), Error> {
        if to.can_accept()
            && let Some(frame) = from.take_tx()
        {
            self.packets += 1;
            #[cfg(test)]
            if frame.bytes()[12..14] == [8, 6] {
                self.arp += 1;
            }
            if !self.drop_packets {
                to.inject(frame.bytes()).map_err(|_| Error::Socket)?;
            }
        }
        Ok(())
    }
}

fn endpoint(port: &mut Port, id: u8) -> Result<Interface, Error> {
    let mac = EthernetAddress([2, 0, 0, 0, 0, id]);
    let config = Config::new(HardwareAddress::Ethernet(mac));
    let mut iface = Interface::new(config, port, Instant::from_millis(0));
    let addr = IpAddress::v4(192, 0, 2, id);
    let mut configured = false;
    iface.update_ip_addrs(|addrs| configured = addrs.push(IpCidr::new(addr, 24)).is_ok());
    configured.then_some(iface).ok_or(Error::Socket)
}

// Intentionally accepts just the fixture's HTTP profile. Check the complete
// message after EOF so trailing, truncated or oversized data cannot leak out.
fn catalog(message: &[u8]) -> Result<&str, Error> {
    let response = core::str::from_utf8(message).map_err(|_| Error::BadResponse)?;
    let (length, body) = response
        .strip_prefix(HEADER)
        .and_then(|s| s.split_once("\r\n\r\n"))
        .ok_or(Error::BadResponse)?;
    if length.is_empty()
        || !length.bytes().all(|ch| ch.is_ascii_digit())
        || length.parse::<usize>() != Ok(body.len())
        || body.is_empty()
    {
        return Err(Error::BadResponse);
    }
    if body.len() > MAX_CATALOG {
        return Err(Error::Capacity);
    }
    Ok(body)
}

/// Fetch the built-in catalog into caller-owned memory. On failure the
/// output buffer remains untouched. No host socket or file is opened.
pub fn fetch_catalog(out: &mut [u8]) -> Result<Receipt<'_>, Error> {
    transfer_catalog(FIXTURE, out)
}

/// Serve the supplied catalog only to the internal client. HTTP framing
/// and UTF-8 are checked here. The caller owns JSON and OPDS validation.
pub fn transfer_catalog<'a>(input: &[u8], out: &'a mut [u8]) -> Result<Receipt<'a>, Error> {
    let mut frame = [0; MAX_REPLY];
    let reply = encode(input, &mut frame)?;
    exchange(reply, out, &mut Link::default())
}

fn encode<'a>(input: &[u8], frame: &'a mut [u8; MAX_REPLY]) -> Result<&'a [u8], Error> {
    let n = input.len();
    if n > MAX_CATALOG {
        return Err(Error::Capacity);
    }
    if n == 0 {
        return Err(Error::BadResponse);
    }
    let mut used = 0;
    let digits = [
        b'0' + (n / 100) as u8,
        b'0' + (n / 10 % 10) as u8,
        b'0' + (n % 10) as u8,
    ];
    let start = if n < 10 {
        2
    } else if n < 100 {
        1
    } else {
        0
    };
    for field in [HEADER.as_bytes(), &digits[start..], b"\r\n\r\n", input] {
        frame[used..used + field.len()].copy_from_slice(field);
        used += field.len();
    }
    Ok(&frame[..used])
}

fn exchange<'a>(reply: &[u8], out: &'a mut [u8], link: &mut Link) -> Result<Receipt<'a>, Error> {
    let (mut local, mut remote) = (Port::default(), Port::default());
    let mut iface = endpoint(&mut local, 1)?;
    let mut peer_iface = endpoint(&mut remote, 2)?;
    let mut storage: [_; 1] = Default::default();
    let mut peer_storage: [_; 1] = Default::default();
    let mut peer_sockets = SocketSet::new(&mut peer_storage[..]);
    let mut buffers = [[0u8; WINDOW]; 4];
    let [client_rx, client_tx, server_rx, server_tx] = buffers
        .each_mut()
        .map(|bytes| tcp::SocketBuffer::new(&mut bytes[..]));
    let mut sockets = SocketSet::new(&mut storage[..]);
    let client = sockets.add(tcp::Socket::new(client_rx, client_tx));
    let server = peer_sockets.add(tcp::Socket::new(server_rx, server_tx));
    peer_sockets
        .get_mut::<tcp::Socket>(server)
        .listen(80)
        .map_err(|_| Error::Socket)?;
    sockets
        .get_mut::<tcp::Socket>(client)
        .connect(iface.context(), (IpAddress::v4(192, 0, 2, 2), 80), 49152)
        .map_err(|_| Error::Socket)?;

    let mut request = [0; GET.len()];
    let mut response = [0; MAX_REPLY];
    let (mut sent, mut received, mut replied, mut used) = (0, 0, 0, 0);
    for tick in 0..2_000 {
        let now = Instant::from_millis(tick * 5);
        iface.poll(now, &mut local, &mut sockets);
        link.relay(&mut local, &mut remote)?;
        peer_iface.poll(now, &mut remote, &mut peer_sockets);
        link.relay(&mut remote, &mut local)?;

        let reader = sockets.get_mut::<tcp::Socket>(client);
        if sent < GET.len() && reader.can_send() {
            sent += reader.send_slice(&GET[sent..]).map_err(|_| Error::Socket)?;
        }
        if reader.can_recv() {
            if used == response.len() {
                return Err(Error::Capacity);
            }
            used += reader
                .recv_slice(&mut response[used..])
                .map_err(|_| Error::Socket)?;
            #[cfg(test)]
            if link.disconnect_after_first_read && used > 0 {
                link.drop_packets = true;
            }
        }
        if sent == GET.len() && !reader.may_recv() {
            let body = catalog(&response[..used])?;
            let dest = out.get_mut(..body.len()).ok_or(Error::Capacity)?;
            dest.copy_from_slice(body.as_bytes());
            return Ok(Receipt {
                catalog: core::str::from_utf8(dest).map_err(|_| Error::BadResponse)?,
                packets: link.packets,
            });
        }

        let peer = peer_sockets.get_mut::<tcp::Socket>(server);
        if peer.can_recv() {
            if received == GET.len() {
                return Err(Error::UnexpectedRequest);
            }
            received += peer
                .recv_slice(&mut request[received..])
                .map_err(|_| Error::Socket)?;
            if request[..received] != GET[..received] {
                return Err(Error::UnexpectedRequest);
            }
        }
        if received == GET.len() && replied < reply.len() && peer.can_send() {
            replied += peer
                .send_slice(&reply[replied..])
                .map_err(|_| Error::Socket)?;
            if replied == reply.len() {
                peer.close();
            }
        }
    }
    Err(Error::Timeout)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalog_crosses_multiple_tcp_windows() {
        let mut out = [0; MAX_CATALOG];
        let receipt = fetch_catalog(&mut out).unwrap();
        assert!(receipt.packets > 3);
        assert!(receipt.catalog.len() > WINDOW);
        assert!(receipt.catalog.contains("The Crossing"));
        assert!(receipt.catalog.contains("books/crossing.epub"));
        assert_eq!(receipt.catalog.as_bytes(), FIXTURE);
    }

    #[test]
    fn accepts_full_capacity_and_multibyte_titles() {
        let mut out = [0; MAX_CATALOG];
        let full = [b' '; MAX_CATALOG];
        for bytes in [b"{}".as_slice(), r#"{"title":"Café"}"#.as_bytes(), &full] {
            let receipt = transfer_catalog(bytes, &mut out).unwrap();
            assert_eq!(receipt.catalog.as_bytes(), bytes);
        }
        assert_eq!(
            transfer_catalog(&[b'x'; MAX_CATALOG + 1], &mut out),
            Err(Error::Capacity)
        );
        assert_eq!(transfer_catalog(b"", &mut out), Err(Error::BadResponse));
        assert_eq!(transfer_catalog(&[255], &mut out), Err(Error::BadResponse));
    }

    #[test]
    fn no_partial_output() {
        let mut out = [0xa5; 16];
        assert_eq!(fetch_catalog(&mut out), Err(Error::Capacity));
        assert_eq!(out, [0xa5; 16]);
    }

    #[test]
    fn catalog_resolves_the_peer_over_arp() {
        let mut link = Link::default();
        let mut frame = [0; MAX_REPLY];
        let reply = encode(FIXTURE, &mut frame).unwrap();
        exchange(reply, &mut [0; MAX_CATALOG], &mut link).unwrap();
        assert_eq!(link.arp, 2);
    }

    #[test]
    fn no_link_times_out() {
        let mut link = Link {
            drop_packets: true,
            ..Default::default()
        };
        assert_eq!(
            exchange(FIXTURE, &mut [0; MAX_CATALOG], &mut link),
            Err(Error::Timeout)
        );
        assert!(link.packets > 1);
    }

    #[test]
    fn lost_link_after_partial_response_keeps_output_untouched() {
        let mut link = Link {
            disconnect_after_first_read: true,
            ..Default::default()
        };
        let mut frame = [0; MAX_REPLY];
        let reply = encode(FIXTURE, &mut frame).unwrap();
        let mut out = [0xa5; MAX_CATALOG];
        assert_eq!(exchange(reply, &mut out, &mut link), Err(Error::Timeout));
        assert!(link.drop_packets);
        assert_eq!(out, [0xa5; MAX_CATALOG]);
    }

    #[test]
    fn checks_response_status_type_and_size() {
        const PREFIX: &[u8] = b"HTTP/1.0 200 OK\r\nContent-Type: application/opds+json\r\nContent-Length: 513\r\n\r\n";
        let mut oversized = [b'x'; MAX_CATALOG + 1 + PREFIX.len()];
        oversized[..PREFIX.len()].copy_from_slice(PREFIX);
        assert_eq!(catalog(&oversized), Err(Error::Capacity));
        let mut frame = [0; MAX_REPLY];
        let reply = encode(FIXTURE, &mut frame).unwrap();
        assert_eq!(catalog(&reply[..reply.len() - 1]), Err(Error::BadResponse));
        let mut bad = [0; MAX_REPLY];
        for i in [9, 30, reply.len() - 1] {
            bad[..reply.len()].copy_from_slice(reply);
            bad[i] = if i == reply.len() - 1 { 0xff } else { b'!' };
            assert_eq!(catalog(&bad[..reply.len()]), Err(Error::BadResponse));
        }
    }
}
