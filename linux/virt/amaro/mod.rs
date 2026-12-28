pub mod display;
#[cfg(fixture)]
mod fixture;
mod hall;
pub mod input;
pub mod power;

use std::{
    fs::{self, File},
    io,
    os::fd::AsRawFd,
};
extern "C" {
    fn ioctl(fd: i32, request: i32, ...) -> i32;
}

// Only fixed ARM32 requests with matching, initialized buffers are used.
fn request<T>(file: &File, op: u32, data: &mut T) -> io::Result<()> {
    let size = ((op >> 16) & 0x3fff) as usize;
    if size != 0 && size != std::mem::size_of::<T>() {
        return Err(io::Error::other("ioctl ABI mismatch"));
    }
    // SAFETY: internal callers use the corresponding fbdev/evdev layouts.
    let ret = unsafe { ioctl(file.as_raw_fd(), op as i32, data as *mut T) };
    match ret {
        -1 => Err(io::Error::last_os_error()),
        0.. => Ok(()),
        _ => Err(io::Error::other("unexpected ioctl result")),
    }
}

// No args performs discovery only. A real run needs an explicit mode,
// a user-supplied shelf and exclusive ownership of the panel and lights.
pub fn configure() -> io::Result<Option<(String, bool)>> {
    let compatible = fs::read("/proc/device-tree/compatible")?;
    #[cfg(fixture)]
    {
        if !compatible
            .split(|c| *c == 0)
            .any(|v| v == b"linux,dummy-virt")
        {
            return Err(io::Error::other("not virt"));
        }
        fixture::setup()?;
        if !fixture::flag("zero.probe") {
            return Ok(Some(("/shelf.bin".into(), true)));
        }
    }
    #[cfg(not(fixture))]
    {
        let model = fs::read_to_string("/proc/device-tree/model")?;
        println!("ZERO model={}", model.trim_end_matches(char::from(0)));
        if model.trim_end_matches(char::from(0)) != "MT8113 Bellatrix device for AO5"
            || !compatible
                .split(|c| *c == 0)
                .any(|s| s == b"mediatek,mt8110")
        {
            return Err(io::Error::other("unverified AO5 board"));
        }
        let args: Vec<_> = std::env::args().skip(1).collect();
        match args.as_slice() {
            [] => (),
            [mode] if mode == "--probe" => (),
            [mode, path] if mode == "--read" || mode == "--read-suspend" => {
                return Ok(Some((path.clone(), mode == "--read-suspend")))
            }
            _ => {
                return Err(io::Error::other(
                    "expected --probe or --read[-suspend] SHELF",
                ))
            }
        }
    }
    let display = display::probe();
    let wake = input::scan(None)?;
    power::probe(&wake);
    display?;
    println!("ZERO probe complete");
    Ok(None)
}
