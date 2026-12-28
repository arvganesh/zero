//! Only compiled for the diskless test guest.
use crate::{Action, HEIGHT, PIXELS, WIDTH};
use std::{
    fs::{self, File},
    io::{self, Write},
    os::unix::fs::FileExt,
    sync::mpsc::Sender,
};
pub fn flag(name: &str) -> bool {
    fs::read_to_string("/proc/cmdline")
        .unwrap_or_default()
        .split_whitespace()
        .any(|s| s == name)
}
pub fn setup() -> io::Result<()> {
    for (i, value) in ["937", "184"].iter().enumerate() {
        let dir = format!("/run/class/backlight/fp9967-bl{i}");
        fs::create_dir_all(&dir)?;
        fs::write(format!("{dir}/brightness"), value)?;
        fs::write(format!("{dir}/max_brightness"), "2047")?;
    }
    if flag("zero.no_wake") {
        fs::write("/sys/class/misc/zero_epd/power/wakeup", "disabled")?;
    }
    let battery = "/run/class/power_supply/bd71827_bat";
    fs::create_dir_all(battery)?;
    fs::write(format!("{battery}/capacity"), "78")?;
    fs::write(
        format!("{battery}/status"),
        if flag("zero.charging") {
            "Charging"
        } else {
            "Discharging"
        },
    )?;
    Ok(())
}
pub struct Mirror {
    file: File,
    gray: Vec<u8>,
    rgb: Vec<u8>,
}
impl Mirror {
    pub fn new() -> io::Result<Self> {
        Ok(Self {
            file: File::options().write(true).open("/dev/fb0")?,
            gray: vec![0; PIXELS],
            rgb: vec![255; 4 * PIXELS],
        })
    }
    pub fn show(&mut self, epd: &File, expected: &[u8]) -> io::Result<()> {
        epd.read_exact_at(&mut self.gray, 0)?;
        if self.gray != expected {
            return Err(io::Error::other("panel mismatch"));
        }
        for (dst, &src) in self.rgb.chunks_exact_mut(4).zip(&self.gray) {
            dst[..3].fill(src)
        }
        self.file.write_all_at(&self.rgb, 0)
    }
}

pub fn bridge(mut file: File, tx: Sender<Action>) -> io::Result<()> {
    let mut epd = File::options().write(true).open("/dev/zero_epd")?;
    let (mut x, mut y) = (0, 0);
    while let Ok(e) = super::input::event(&mut file) {
        let packet = match e {
            (3, 0, v) => {
                x = v.clamp(0, 32767) as u32 * WIDTH as u32 / 32768;
                continue;
            }
            (3, 1, v) => {
                y = v.clamp(0, 32767) as u32 * HEIGHT as u32 / 32768;
                continue;
            }
            (1, 272 | 330, 1) => [0u32, x, y],
            (1, 46, 1) => [1, 1, 0], // C close
            (1, 24, 1) => [1, 0, 0], // O open
            (1, 31, 1) => [2, 0, 0], // S power
            (1, 16, 1) => {
                let _ = tx.send(Action::Quit);
                break;
            }
            _ => continue,
        };
        epd.write_all(&packet.map(u32::to_le_bytes).concat())?;
    }
    Ok(())
}
