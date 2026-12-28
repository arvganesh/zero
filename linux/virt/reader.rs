//! Zero's ARM32 frontend. Layout is prepared by the host EPUB importer.
#[cfg(amaro)]
mod amaro;
#[cfg(not(amaro))]
mod power;
use std::{
    fs::File,
    io::{self, Read},
    os::unix::fs::FileExt,
    sync::mpsc,
    time::Instant,
};

#[cfg(not(amaro))]
use std::{
    fs::{self, OpenOptions},
    thread,
};

const WIDTH: usize = 1272;
const HEIGHT: usize = 1696;
const PIXELS: usize = WIDTH * HEIGHT;

#[derive(Debug)]
enum Action {
    Open(usize),
    Tap(usize, bool),
    Home,
    Next,
    Back,
    Quit,
    Sleep,
    #[cfg(amaro)]
    Lid(bool),
}

#[cfg(not(amaro))]
fn input(mut device: File, tx: mpsc::Sender<Action>) {
    // ARM32 evdev uses two 32-bit timeval fields followed by type, code, value.
    let mut event = [0; 16];
    let (mut x, mut y, mut pressed) = (0, 0, false);
    while device.read_exact(&mut event).is_ok() {
        let kind = u16::from_le_bytes([event[8], event[9]]);
        let code = u16::from_le_bytes([event[10], event[11]]);
        let v = i32::from_le_bytes(event[12..].try_into().unwrap());
        let action = match (kind, code, v) {
            (1, 2..=4, 1) => Action::Open(usize::from(code - 2)),
            (1, 1 | 102, 1) => Action::Home,
            (1, 31 | 116 | 142, 1) => Action::Sleep,
            (1, 16, 1) => Action::Quit,
            (1, 28 | 57 | 106, 1) => Action::Next,
            (1, 105, 1) => Action::Back,
            (3, 0, _) => {
                x = v;
                continue;
            }
            (3, 1, _) => {
                y = v;
                continue;
            }
            (1, 272 | 330, 1) => {
                pressed = true;
                continue;
            }
            (0, 0, _) if pressed => {
                pressed = false;
                // QEMU virtio-tablet reports absolute positions in 0..32767.
                Action::Tap(y.clamp(0, 32767) as usize * HEIGHT / 32768, x >= 16384)
            }
            _ => continue,
        };
        if tx.send(action).is_err() {
            break;
        }
    }
}

// Keep Home resident and alternate two page buffers. Clear only the ink
// spans from the previous use, since the remaining paper is already white.
#[derive(Default)]
struct Surface {
    frame: Option<usize>,
    pixels: Vec<u8>,
    ink: Vec<std::ops::Range<usize>>,
}

impl Surface {
    fn load(
        &mut self,
        frame: usize,
        shelf: &File,
        (offset, len): (u64, usize),
        packed: &mut [u8],
    ) -> io::Result<()> {
        shelf.read_exact_at(&mut packed[..len], offset)?;
        if self.pixels.is_empty() {
            self.pixels = vec![255; if cfg!(amaro) { PIXELS } else { 4 * PIXELS }];
        }
        for range in self.ink.drain(..) {
            self.pixels[range].fill(255);
        }
        let mut spans = &packed[..len];
        while !spans.is_empty() {
            let mut header = [0; 8];
            spans.read_exact(&mut header)?;
            let x = u32::from_le_bytes(header[..4].try_into().unwrap()) as usize;
            let n = u32::from_le_bytes(header[4..].try_into().unwrap()) as usize;
            if n > spans.len() || !(x | n).is_multiple_of(4) {
                return Err(io::Error::other("invalid span length"));
            }
            let range = if cfg!(amaro) {
                x / 4..(x / 4 + n / 4)
            } else {
                x..x.saturating_add(n)
            };
            let dest = self
                .pixels
                .get_mut(range.clone())
                .ok_or_else(|| io::Error::other("invalid pixel span"))?;
            if cfg!(amaro) {
                for (pixel, rgba) in dest.iter_mut().zip(spans[..n].chunks_exact(4)) {
                    *pixel = rgba[0];
                }
                spans = &spans[n..];
            } else {
                spans.read_exact(dest)?;
            }
            self.ink.push(range);
        }
        self.frame = Some(frame);
        Ok(())
    }
}

fn main() -> io::Result<()> {
    let started = Instant::now();
    #[cfg(amaro)]
    let Some((shelf_path, suspend)) = amaro::configure()?
    else {
        return Ok(());
    };
    #[cfg(amaro)]
    let mut fb = amaro::display::Display::open()?;
    #[cfg(not(amaro))]
    let (fb, shelf_path) = {
        let read = |field| fs::read_to_string(format!("/sys/class/graphics/fb0/{field}"));
        let size = read("virtual_size")?;
        let depth = read("bits_per_pixel")?;
        let stride = read("stride")?;
        println!("ZERO fb {} {} {}", size.trim(), depth.trim(), stride.trim());
        if size.trim() != "1272,1696" || depth.trim() != "32" || stride.trim() != "5088" {
            return Err(io::Error::other("unexpected virtual display mode"));
        }
        let fb = OpenOptions::new().write(true).open("/dev/fb0")?;
        (fb, "/shelf.bin")
    };
    let mut shelf = File::open(shelf_path)?;
    let mut counts = [0u8; 3];
    shelf.read_exact(&mut counts)?;
    let counts = counts.map(usize::from);
    let frames = counts.iter().sum::<usize>() + 1;
    let mut offsets = Vec::new();
    let mut pos = 3u64;
    for _ in 0..frames {
        let mut bytes = [0; 4];
        shelf.read_exact_at(&mut bytes, pos)?;
        let len = u32::from_le_bytes(bytes) as usize;
        offsets.push((pos + 4, len));
        pos += 4 + len as u64;
    }
    if counts.contains(&0) || shelf.metadata()?.len() != pos {
        return Err(io::Error::other("invalid shelf"));
    }
    // Keep the same mappings hot. Faulting in a fresh 8 MiB mapping on
    // every page is much more expensive under TCG than clearing the pixels.
    let mut packed = vec![0; offsets.iter().map(|x| x.1).max().unwrap()];
    let mut cache: [Surface; 3] = Default::default();
    let (tx, rx) = mpsc::channel();
    #[cfg(amaro)]
    let mut pm = amaro::power::Policy::new(amaro::input::scan(Some(&tx))?, suspend);
    #[cfg(not(amaro))]
    for entry in fs::read_dir("/dev/input")? {
        let entry = entry?;
        if entry.file_name().as_encoded_bytes().starts_with(b"event") {
            let dev = File::open(entry.path())?;
            let tx = tx.clone();
            thread::spawn(move || input(dev, tx));
        }
    }
    drop(tx);
    #[cfg(not(amaro))]
    let mut pm = None;
    let mut current = None;
    let mut positions = [0usize; 3];
    let mut last = usize::MAX;
    let mut start = started;
    loop {
        let frame = current.map_or(0, |b: usize| {
            1 + counts[..b].iter().sum::<usize>() + positions[b]
        });
        if frame != last {
            let surface = &mut cache[if frame == 0 { 0 } else { 1 + frame % 2 }];
            let hit = surface.frame == Some(frame);
            if !hit {
                surface.load(frame, &shelf, offsets[frame], &mut packed)?;
            }
            #[cfg(amaro)]
            fb.show(&surface.pixels, frame == 0 || last == 0)?;
            #[cfg(not(amaro))]
            fb.write_all_at(&surface.pixels, 0)?;
            println!(
                "ZERO frame={frame} submit_us={} hit={hit}",
                start.elapsed().as_micros()
            );
            // Warm the two allocations after Home is visible, before
            // handling page turns. No further full-frame allocations.
            if last == usize::MAX {
                for n in [1, 2] {
                    cache[1 + n % 2].load(n, &shelf, offsets[n], &mut packed)?;
                }
                #[cfg(not(amaro))]
                {
                    pm = power::start();
                }
                println!("ZERO ready");
            }
            last = frame;
        }
        #[cfg(amaro)]
        let action = pm.next(&rx);
        #[cfg(not(amaro))]
        let action = rx
            .recv()
            .map_err(|_| io::Error::other("input disconnected"))?;
        start = Instant::now();
        #[cfg(not(amaro))]
        if let Some(policy) = &pm {
            policy.input(start, matches!(action, Action::Sleep));
        }
        let action = match action {
            Action::Tap(y, right) => {
                if current.is_none() {
                    Action::Open(if y < 1100 {
                        0
                    } else if y < 1365 {
                        1
                    } else {
                        2
                    })
                } else if y < 155 {
                    Action::Home
                } else if !right {
                    Action::Back
                } else {
                    Action::Next
                }
            }
            other => other,
        };
        match action {
            Action::Tap(..) => unreachable!(),
            #[cfg(amaro)]
            Action::Lid(_) => continue,
            Action::Sleep => continue,
            Action::Quit => break,
            Action::Home => current = None,
            Action::Open(i) => current = Some(i),
            Action::Next => match current {
                Some(b) => positions[b] = (positions[b] + 1).min(counts[b] - 1),
                None => current = Some(0),
            },
            Action::Back => {
                if let Some(b) = current {
                    positions[b] = positions[b].saturating_sub(1);
                }
            }
        }
    }
    Ok(())
}
