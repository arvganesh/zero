//! Linux type-B multitouch. Coordinates are persistent per slot: evdev
//! suppresses unchanged axes even when the tracking ID changes.
use super::request;
use crate::{Action, HEIGHT, WIDTH};
use std::{
    fs::{self, File},
    io::{self, Read},
    path::PathBuf,
    sync::mpsc::Sender,
    thread,
};

#[derive(Clone, Copy, Debug)]
struct Axis(i32, i32);
impl Axis {
    fn read(file: &File, code: u32) -> io::Result<Self> {
        let mut info = [0i32; 6];
        request(file, 0x80184540 + code, &mut info)?;
        if info[1] >= info[2] {
            return Err(io::Error::other("invalid touch axis"));
        }
        Ok(Self(info[1], info[2]))
    }
    fn scale(self, value: i32, length: usize) -> usize {
        let d = i64::from(value.clamp(self.0, self.1)) - i64::from(self.0);
        (d * (length - 1) as i64 / (i64::from(self.1) - i64::from(self.0))) as usize
    }
}
#[derive(Clone, Copy, Default)]
struct Slot {
    down: bool,
    x: i32,
    y: i32,
}
struct Touch {
    x: Axis,
    y: Axis,
    slots: Vec<Slot>,
    selected: usize,
    blocked: bool,
    start: Option<(usize, usize)>,
}
impl Touch {
    fn read(file: &File) -> io::Result<Self> {
        let slots = Axis::read(file, 0x2f)?;
        if slots.0 != 0 || slots.1 > 31 {
            return Err(io::Error::other("unsupported slot range"));
        }
        let mut t = Self {
            x: Axis::read(file, 0x35)?,
            y: Axis::read(file, 0x36)?,
            slots: vec![Slot::default(); slots.1 as usize + 1],
            selected: 0,
            blocked: false,
            start: None,
        };
        let mut info = [0i32; 6];
        request(file, 0x8018456f, &mut info)?;
        t.selected = info[0] as usize;
        for axis in [0x39, 0x35, 0x36] {
            // EVIOCGMTSLOTS, room for 32 slots plus axis code.
            let mut state = [0i32; 33];
            state[0] = axis;
            request(file, 0x8084450a, &mut state)?;
            for (slot, &v) in t.slots.iter_mut().zip(&state[1..]) {
                match axis {
                    0x39 => slot.down = v >= 0,
                    0x35 => slot.x = v,
                    _ => slot.y = v,
                }
            }
        }
        t.blocked = t.slots.iter().any(|s| s.down);
        Ok(t)
    }
    fn abs(&mut self, code: u16, v: i32) {
        if code == 0x2f {
            self.selected = v as usize;
        }
        let Some(slot) = self.slots.get_mut(self.selected) else {
            self.blocked = true;
            return;
        };
        match code {
            0x39 => {
                if v >= 0 && (slot.down || self.start.is_some()) {
                    self.blocked = true;
                }
                slot.down = v >= 0;
            }
            0x35 => slot.x = v,
            0x36 => slot.y = v,
            _ => (),
        }
    }
    fn sync(&mut self) -> Option<Action> {
        let mut active = self.slots.iter().filter(|s| s.down);
        if let Some(s) = active.next() {
            let (x, y) = (self.x.scale(s.x, WIDTH), self.y.scale(s.y, HEIGHT));
            let &(x0, y0) = &*self.start.get_or_insert((x, y));
            self.blocked |= active.next().is_some() || x.abs_diff(x0) > 48 || y.abs_diff(y0) > 48;
            None
        } else {
            let start = self.start.take();
            if std::mem::take(&mut self.blocked) {
                None
            } else {
                start.map(|(x, y)| Action::Tap(y, x >= WIDTH / 2))
            }
        }
    }
}

pub(super) fn event(file: &mut File) -> io::Result<(u16, u16, i32)> {
    let mut e = [0; 16];
    file.read_exact(&mut e)?;
    Ok((
        u16::from_le_bytes([e[8], e[9]]),
        u16::from_le_bytes([e[10], e[11]]),
        i32::from_le_bytes([e[12], e[13], e[14], e[15]]),
    ))
}

fn listen(mut file: File, mut touch: Option<Touch>, tx: &Sender<Action>) -> io::Result<()> {
    let mut dropped = false;
    loop {
        let (kind, code, v) = event(&mut file)?;
        if (kind, code) == (0, 3) {
            dropped = true;
        }
        if dropped {
            if (kind, code) == (0, 0) {
                dropped = false;
                if touch.is_some() {
                    touch = Some(Touch::read(&file)?);
                }
            }
            continue;
        }
        let action = match (kind, code, v) {
            (1, 116, 1) => Some(Action::Sleep),
            (3, _, _) => {
                if let Some(t) = &mut touch {
                    t.abs(code, v)
                }
                None
            }
            (0, 0, _) => touch.as_mut().and_then(Touch::sync),
            _ => None,
        };
        if let Some(a) = action {
            if tx.send(a).is_err() {
                return Ok(());
            }
        }
    }
}

#[derive(Default)]
pub struct Wake {
    pub key: Vec<PathBuf>,
    pub hall: Vec<PathBuf>,
}

pub fn scan(tx: Option<&Sender<Action>>) -> io::Result<Wake> {
    let mut wake = Wake::default();
    let mut panels = 0;
    for entry in fs::read_dir("/dev/input")? {
        let entry = entry?;
        if !entry.file_name().as_encoded_bytes().starts_with(b"event") {
            continue;
        }
        let file = File::open(entry.path())?;
        let mut abs = [0u32; 2];
        let mut keys = [0u32; 4];
        request(&file, 0x80084523, &mut abs)?;
        request(&file, 0x80104521, &mut keys)?;
        let has_power = keys[3] & (1 << 20) != 0;
        let mt = [0x2f, 0x35, 0x36, 0x39]
            .iter()
            .all(|c| abs[1] & (1u32 << (c - 32)) != 0);
        let path = PathBuf::from("/sys/class/input")
            .join(entry.file_name())
            .join("device");
        let name = fs::read_to_string(path.join("name"))?;
        let power = has_power
            && (name.trim() == "bd71828-pwrkey" || (cfg!(fixture) && name.trim() == "fts_ts"));
        let mt = mt && name.trim() == "fts_ts";
        println!("ZERO input {} mt={mt} power={power}", name.trim());
        let touch = if mt {
            panels += 1;
            let touch = Touch::read(&file)?;
            println!(
                "ZERO touch x={:?} y={:?} slots={}",
                touch.x,
                touch.y,
                touch.slots.len()
            );
            Some(touch)
        } else {
            None
        };
        let node = path.join("device/power/wakeup");
        if power {
            wake.key.push(node)
        }
        if let Some(tx) = tx.cloned() {
            if !mt && !power {
                #[cfg(fixture)]
                thread::spawn(move || super::fixture::bridge(file, tx));
                continue;
            }
            thread::spawn(move || {
                if let Err(e) = listen(file, touch, &tx) {
                    eprintln!("ZERO input disconnected {e}");
                    let _ = tx.send(Action::Quit);
                }
            });
        }
    }
    if panels != 1 {
        return Err(io::Error::other("expected one type-B touchscreen"));
    }
    match super::hall::start(tx) {
        Ok(node) => wake.hall.push(node),
        Err(e) => eprintln!("ZERO hall unavailable, disabling system suspend: {e}"),
    }
    Ok(wake)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tap_repeat_drag_and_multi() {
        let mut t = Touch {
            x: Axis(-50, 950),
            y: Axis(100, 1100),
            selected: 0,
            slots: vec![Slot::default(); 2],
            blocked: false,
            start: None,
        };
        t.abs(0x35, 950);
        t.abs(0x36, 1100);
        for id in 1..=2 {
            t.abs(0x39, id);
            assert!(t.sync().is_none());
            t.abs(0x39, -1);
            assert!(matches!(t.sync(), Some(Action::Tap(1695, true))));
            assert!(t.sync().is_none());
        }
        t.abs(0x39, 3);
        t.sync();
        t.abs(0x35, -50);
        t.sync();
        t.abs(0x39, -1);
        assert!(t.sync().is_none());
        t.abs(0x39, 4);
        t.sync();
        t.abs(0x2f, 1);
        t.abs(0x39, 5);
        t.sync();
        t.abs(0x39, -1);
        t.sync();
        t.abs(0x2f, 0);
        t.abs(0x39, -1);
        assert!(t.sync().is_none());
    }
}
