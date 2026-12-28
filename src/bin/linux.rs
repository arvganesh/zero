//! Single-threaded static Linux init, with one forked display process.
use inklab::{BYTES, Device, Frames, benchmark, consume};
use std::fmt;
use std::io::{self, Write};
use std::os::unix::net::UnixDatagram;

mod mailbox;
use mailbox::Mailbox;

enum Client {
    Socket(UnixDatagram, Option<u64>),
    Futex(&'static Mailbox, Option<u64>),
}
impl Client {
    fn call(&self, ticket: u8) -> io::Result<u64> {
        match self {
            Self::Socket(socket, _) => {
                socket.send(&[ticket])?;
                let mut bytes = [0; 8];
                if socket.recv(&mut bytes)? != 8 {
                    return Err(io::Error::other("short reply"));
                }
                Ok(u64::from_ne_bytes(bytes))
            }
            Self::Futex(channel, _) => channel.call(ticket),
        }
    }
    fn next(&self) -> io::Result<u8> {
        match self {
            Self::Socket(socket, _) => {
                let mut buf = [0];
                if socket.recv(&mut buf)? != 1 {
                    return Err(io::Error::other("empty request"));
                }
                Ok(buf[0])
            }
            Self::Futex(channel, _) => channel.receive(),
        }
    }
    fn reply(&self, value: u64) -> io::Result<()> {
        match self {
            Self::Socket(socket, _) => socket.send(&value.to_ne_bytes()).map(|_| ()),
            Self::Futex(channel, _) => channel.reply(value),
        }
    }
}
impl fmt::Write for Client {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        io::stdout().write_all(s.as_bytes()).map_err(|_| fmt::Error)
    }
}
impl Device for Client {
    fn frequency(&self) -> u64 {
        inklab::frequency()
    }
    fn ticks(&self) -> u64 {
        inklab::counter()
    }
    fn accept(&mut self, slot: u8) {
        let result = self.call(slot).expect("display handoff");
        match self {
            Self::Socket(_, pending) | Self::Futex(_, pending) => *pending = Some(result),
        }
    }
    fn busy(&self) -> bool {
        false // IPC is synchronous — always done immediately
    }
    fn complete(&mut self) -> u64 {
        match self {
            Self::Socket(_, pending) | Self::Futex(_, pending) => {
                pending.take().expect("complete without accept")
            }
        }
    }
}

fn serve(socket: Client, frames: *const Frames) -> io::Result<()> {
    loop {
        let slot = socket.next()?;
        if slot == 255 {
            return socket.reply(0);
        }
        // SAFETY: mapped for the process lifetime, immutable between request and ack.
        let hash = consume(slot, unsafe { &*frames }).expect("valid ticket");
        socket.reply(hash)?;
    }
}

fn main() -> io::Result<()> {
    if std::process::id() != 1 || !std::path::Path::new("/.inklab-guest").is_file() {
        return Err(io::Error::other(
            "This executable runs only as the Zero QEMU init",
        ));
    }
    let futex = std::env::args().any(|arg| arg == "futex");
    let (client, server) = if futex {
        let channel = Mailbox::allocate()?;
        (Client::Futex(channel, None), Client::Futex(channel, None))
    } else {
        let (a, b) = UnixDatagram::pair()?;
        (Client::Socket(a, None), Client::Socket(b, None))
    };
    // SAFETY: the anonymous mapping is checked before use and remains live through shutdown.
    let mem = unsafe {
        libc::mmap(
            std::ptr::null_mut(),
            BYTES,
            libc::PROT_READ | libc::PROT_WRITE,
            libc::MAP_SHARED | libc::MAP_ANONYMOUS,
            -1,
            0,
        )
    };
    if mem == libc::MAP_FAILED {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: init has not created any threads. Each process owns one socket.
    let pid = unsafe { libc::fork() };
    match pid {
        -1 => return Err(io::Error::last_os_error()),
        0 => {
            drop(client);
            // SAFETY: change only the child's mapping. The producer waits for an ack
            // before any mutation. Acquire a short-lived borrow for each submission.
            unsafe {
                assert_eq!(libc::mprotect(mem, BYTES, libc::PROT_READ), 0);
                serve(server, mem.cast::<Frames>())?;
                libc::_exit(0)
            }
        }
        _ => {
            drop(server);
            let mut device = client;
            // SAFETY: only this process writes the zero-initialized memory.
            benchmark(&mut device, unsafe { &mut *mem.cast::<Frames>() }).expect("report");
            device.call(255)?;
            let mut status = 0;
            // SAFETY: wait for our child and power down the disposable VM as init.
            unsafe {
                assert_eq!(libc::waitpid(pid, &mut status, 0), pid);
                assert_eq!(status, 0);
                println!("DONE {}", if futex { "futex" } else { "linux" });
                assert_eq!(libc::reboot(libc::RB_POWER_OFF), 0);
            }
        }
    }
    Ok(())
}
