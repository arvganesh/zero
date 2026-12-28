//! drivers/char/eink_hall.c disables HALL_INPUT_EVENT on AO5. Listen for
//! kernel kobject notifications, then read the driver's debounced state.
//! The separate BD71828 Hall device uses different online/offline semantics.
use crate::Action;
use std::{
    fs::{self, File},
    io,
    os::fd::{AsRawFd, FromRawFd},
    path::{Path, PathBuf},
    sync::mpsc::Sender,
    thread,
};

const DEVICE: &str = if cfg!(fixture) {
    "/sys/class/misc/zero_epd"
} else {
    "/sys/bus/platform/devices/eink_hall"
};

#[repr(C)]
struct Address {
    family: u16,
    pad: u16,
    pid: u32,
    groups: u32,
}
extern "C" {
    fn socket(domain: i32, kind: i32, protocol: i32) -> i32;
    fn bind(fd: i32, addr: *const Address, len: u32) -> i32;
    fn recvfrom(
        fd: i32,
        buf: *mut u8,
        len: usize,
        flags: i32,
        addr: *mut Address,
        size: *mut u32,
    ) -> isize;
}
fn channel() -> io::Result<File> {
    // SAFETY: AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT.
    let fd = unsafe { socket(16, 2 | 0x80000, 15) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: the socket was just created and has no other owner.
    let file = unsafe { File::from_raw_fd(fd) };
    let addr = Address {
        family: 16,
        pad: 0,
        pid: 0,
        groups: 1,
    };
    // SAFETY: the initialized sockaddr_nl is valid throughout bind.
    if unsafe { bind(fd, &addr, std::mem::size_of::<Address>() as u32) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(file)
}
fn relevant(pid: u32, buf: &[u8], path: &[u8]) -> bool {
    let fields = buf.split(|b| *b == 0);
    pid == 0
        && fields.clone().any(|s| s == path)
        && fields
            .into_iter()
            .any(|s| matches!(s, b"HALLSENSOR=opened" | b"HALLSENSOR=closed"))
}
fn state(path: &Path) -> io::Result<bool> {
    match fs::read_to_string(path.join("hall_detect"))?.trim() {
        "0" => Ok(false),
        "1" => Ok(true),
        _ => Err(io::Error::other("invalid Hall state")),
    }
}
fn watch(file: File, path: PathBuf, mut closed: bool, tx: &Sender<Action>) -> io::Result<()> {
    let field = format!(
        "DEVPATH=/{}",
        path.strip_prefix("/sys")
            .map_err(io::Error::other)?
            .to_string_lossy()
    );
    let mut data = [0; 8192];
    loop {
        let mut addr = Address {
            family: 0,
            pad: 0,
            pid: 0,
            groups: 0,
        };
        let mut size = std::mem::size_of::<Address>() as u32;
        // SAFETY: writable buffer, sockaddr and socklen live through recvfrom.
        let n = unsafe {
            recvfrom(
                file.as_raw_fd(),
                data.as_mut_ptr(),
                data.len(),
                0,
                &mut addr,
                &mut size,
            )
        };
        if n < 0 {
            let e = io::Error::last_os_error();
            if e.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            if e.raw_os_error() != Some(105) {
                return Err(e);
            } // ENOBUFS: resample after a lost message.
        } else if !relevant(addr.pid, &data[..n as usize], field.as_bytes()) {
            continue;
        }
        let next = state(&path)?;
        if next != closed && tx.send(Action::Lid(next)).is_err() {
            return Ok(());
        }
        closed = next;
    }
}

pub fn start(tx: Option<&Sender<Action>>) -> io::Result<PathBuf> {
    let path = fs::canonicalize(DEVICE)?;
    let file = channel()?;
    let closed = state(&path)?;
    println!("ZERO hall path={} closed={closed}", path.display());
    let wake = path.join("power/wakeup");
    if let Some(tx) = tx.cloned() {
        if closed {
            let _ = tx.send(Action::Lid(true));
        }
        thread::spawn(move || {
            if let Err(e) = watch(file, path, closed, &tx) {
                eprintln!("ZERO hall disconnected {e}");
                let _ = tx.send(Action::Quit);
            }
        });
    }
    Ok(wake)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_kernel_messages_for_exact_path() {
        let data=b"offline@/devices/platform/eink_hall\0DEVPATH=/devices/platform/eink_hall\0HALLSENSOR=opened\0";
        let path = b"DEVPATH=/devices/platform/eink_hall";
        assert!(relevant(0, data, path));
        assert!(!relevant(5, data, path));
        assert!(!relevant(0, data, b"DEVPATH=/devices/platform/eink"));
        assert!(!relevant(0, b"DEVPATH=/devices/platform/eink_hall\0", path));
    }
}
