//! Single producer, single consumer RPC for Linux. Sleeping waits with no polling.
//! The shared control page is separate from the read-only child pixel mapping.
use std::{
    io,
    sync::atomic::{AtomicU32, AtomicU64, Ordering},
};

#[repr(C)]
pub struct Mailbox {
    // 0 = reply available / idle. The request value is ticket + 1.
    state: AtomicU32,
    answer: AtomicU64,
}

impl Mailbox {
    pub fn allocate() -> io::Result<&'static Self> {
        // SAFETY: anonymous, page-aligned storage lives for the VM lifetime. Both
        // processes share the mapping after fork and only touch it via atomics.
        unsafe {
            let ptr = libc::mmap(
                std::ptr::null_mut(),
                std::mem::size_of::<Self>(),
                libc::PROT_READ | libc::PROT_WRITE,
                libc::MAP_SHARED | libc::MAP_ANONYMOUS,
                -1,
                0,
            );
            if ptr == libc::MAP_FAILED {
                return Err(io::Error::last_os_error());
            }
            let ptr = ptr.cast::<Self>();
            ptr.write(Self {
                state: AtomicU32::new(0),
                answer: AtomicU64::new(0),
            });
            Ok(&*ptr)
        }
    }

    fn until(&self, idle: bool) -> io::Result<u32> {
        loop {
            let seen = self.state.load(Ordering::Acquire);
            if (seen == 0) == idle {
                return Ok(seen);
            }
            let limit = libc::timespec {
                tv_sec: 5,
                tv_nsec: 0,
            };
            // SAFETY: a stable 32-bit futex word. The kernel compares it to seen
            // before sleeping, avoiding a lost wake between the load and wait.
            let rc = unsafe {
                libc::syscall(
                    libc::SYS_futex,
                    self.state.as_ptr(),
                    libc::FUTEX_WAIT,
                    seen,
                    &limit,
                    std::ptr::null::<u32>(),
                    0,
                )
            };
            if rc == -1 {
                let e = io::Error::last_os_error();
                if !matches!(e.raw_os_error(), Some(libc::EINTR | libc::EAGAIN)) {
                    return Err(e);
                }
            }
        }
    }

    fn publish(&self, next: u32) -> io::Result<()> {
        self.state.store(next, Ordering::Release);
        // SAFETY: only the peer can be waiting on this shared word.
        let rc =
            unsafe { libc::syscall(libc::SYS_futex, self.state.as_ptr(), libc::FUTEX_WAKE, 1) };
        if rc == -1 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    pub fn call(&self, ticket: u8) -> io::Result<u64> {
        self.publish(u32::from(ticket) + 1)?;
        self.until(true)?;
        Ok(self.answer.load(Ordering::Relaxed))
    }
    pub fn receive(&self) -> io::Result<u8> {
        let request = self.until(false)?;
        (request - 1)
            .try_into()
            .map_err(|_| io::Error::other("invalid ticket"))
    }
    pub fn reply(&self, value: u64) -> io::Result<()> {
        self.answer.store(value, Ordering::Relaxed);
        self.publish(0)
    }
}
