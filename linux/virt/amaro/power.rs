//! Run only between completed updates. No timer ticks or sysfs reads on turns.
use super::input::Wake;
use crate::Action;
use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::mpsc::{Receiver, RecvTimeoutError, TryRecvError},
    time::{Duration, Instant},
};

const CLASS: &str = if cfg!(fixture) {
    "/run/class"
} else {
    "/sys/class"
};
const LIGHTS: [&str; 2] = ["backlight/fp9967-bl0", "backlight/fp9967-bl1"];
fn read(p: impl AsRef<Path>) -> io::Result<String> {
    Ok(fs::read_to_string(p)?.trim().to_owned())
}
fn number(p: impl AsRef<Path>) -> io::Result<u32> {
    read(p)?
        .parse()
        .map_err(|_| io::Error::other("invalid sysfs number"))
}
fn battery() -> io::Result<bool> {
    let path = Path::new(CLASS).join("power_supply/bd71827_bat");
    let percent = number(path.join("capacity"))?;
    let status = read(path.join("status"))?;
    println!("ZERO battery capacity={percent} status={status}");
    Ok((1..=100).contains(&percent) && status == "Discharging")
}

#[derive(Default)]
struct Lights(Vec<(PathBuf, u32)>);
impl Lights {
    fn snapshot() -> io::Result<Self> {
        let mut values = Vec::new();
        for name in LIGHTS {
            let dir = Path::new(CLASS).join(name);
            let path = dir.join("brightness");
            let value = number(&path)?;
            if number(dir.join("max_brightness"))? != 2047 || value > 2047 {
                return Err(io::Error::other("unexpected frontlight range"));
            }
            values.push((path, value));
        }
        Ok(Self(values))
    }
    fn off(&mut self) -> io::Result<()> {
        for (p, v) in &self.0 {
            if *v != 0 {
                fs::write(p, "0")?;
            }
        }
        #[cfg(fixture)]
        println!("ZERO lights off {:?}", levels()?);
        Ok(())
    }
    fn restore(&mut self) -> io::Result<()> {
        let mut error = None;
        self.0.retain(|(p, v)| {
            if *v == 0 {
                return false;
            }
            if let Err(e) = fs::write(p, v.to_string()) {
                error = Some(e);
                true
            } else {
                false
            }
        });
        if let Some(e) = error {
            return Err(e);
        }
        #[cfg(fixture)]
        println!("ZERO lights restored {:?}", levels()?);
        Ok(())
    }
}
#[cfg(fixture)]
fn levels() -> io::Result<Vec<u32>> {
    LIGHTS
        .iter()
        .map(|p| number(Path::new(CLASS).join(p).join("brightness")))
        .collect()
}
// Only arm the rollback guard once all channels have been validated.
struct Dark {
    saved: Lights,
}
impl Drop for Dark {
    fn drop(&mut self) {
        if !self.saved.0.is_empty() {
            if let Err(e) = self.saved.restore() {
                eprintln!("ZERO light restore failed {e}")
            }
        }
    }
}

fn enabled(paths: &[PathBuf]) -> bool {
    !paths.is_empty() && paths.iter().all(|p| read(p).is_ok_and(|s| s == "enabled"))
}
fn can_suspend(wake: &Wake) -> bool {
    enabled(&wake.key)
        && enabled(&wake.hall)
        && read("/sys/power/state").is_ok_and(|s| s.split_whitespace().any(|x| x == "freeze"))
}
pub fn probe(wake: &Wake) {
    println!(
        "ZERO wake key={:?} lid={:?} freeze={}",
        wake.key,
        wake.hall,
        can_suspend(wake)
    );
    println!(
        "ZERO frontlight {:?} battery_ok={:?}",
        Lights::snapshot().map(|l| l.0),
        battery()
    );
}

pub struct Policy {
    wake: Wake,
    suspend: bool,
    idle: Duration,
    closed: bool,
    resumed: Option<Instant>,
}
impl Policy {
    pub fn new(wake: Wake, suspend: bool) -> Self {
        let idle = Duration::from_secs(120);
        #[cfg(fixture)]
        let idle = if super::fixture::flag("zero.fast") {
            Duration::from_secs(2)
        } else {
            idle
        };
        println!(
            "ZERO power idle={} suspend={} eligible={}",
            idle.as_secs(),
            suspend,
            can_suspend(&wake)
        );
        Self {
            wake,
            suspend,
            idle,
            closed: false,
            resumed: None,
        }
    }

    fn sleep(&mut self, rx: &Receiver<Action>, reason: &str) -> io::Result<Option<Action>> {
        let system = self.suspend && can_suspend(&self.wake) && battery().unwrap_or(false);
        let mut dark = Dark {
            saved: Lights::snapshot()?,
        };
        dark.saved.off()?;
        if system {
            let count = read("/sys/power/wakeup_count")?;
            match rx.try_recv() {
                Ok(action) => return Ok(Some(action)),
                Err(TryRecvError::Disconnected) => return Ok(Some(Action::Quit)),
                Err(TryRecvError::Empty) => (),
            }
            fs::write("/sys/power/wakeup_count", count)?;
            println!("ZERO suspend reason={reason}");
            let mode = "freeze";
            #[cfg(fixture)]
            let mode = if super::fixture::flag("zero.fail_sleep") {
                "invalid"
            } else {
                mode
            };
            fs::write("/sys/power/state", mode)?;
            self.resumed = Some(Instant::now());
            println!(
                "ZERO resumed success={}",
                read("/sys/power/suspend_stats/success").unwrap_or_default()
            );
        } else {
            println!("ZERO standby reason={reason}");
        }
        // Unrelated interrupts must not illuminate a closed cover. In
        // light-only standby let the first tap through to the reader.
        let next = if self.closed || !system {
            loop {
                match rx.recv() {
                    Ok(Action::Lid(true)) => self.closed = true,
                    Ok(Action::Lid(false)) => {
                        self.closed = false;
                        break None;
                    }
                    Ok(Action::Quit) | Err(_) => break Some(Action::Quit),
                    Ok(_) if self.closed => continue,
                    Ok(Action::Sleep) => break None,
                    Ok(a) => break Some(a),
                }
            }
        } else {
            None
        };
        dark.saved.restore()?;
        Ok(next)
    }

    pub fn next(&mut self, rx: &Receiver<Action>) -> Action {
        let mut pending = None;
        loop {
            let event = if let Some(a) = pending.take() {
                Ok(a)
            } else {
                rx.recv_timeout(self.idle)
            };
            let reason = match event {
                Err(RecvTimeoutError::Disconnected) => return Action::Quit,
                Err(RecvTimeoutError::Timeout) => "idle",
                Ok(Action::Lid(closed)) => {
                    self.closed = closed;
                    if !closed {
                        continue;
                    }
                    "lid"
                }
                Ok(Action::Quit) => return Action::Quit,
                Ok(_) if self.closed => continue,
                Ok(Action::Sleep) => {
                    if self
                        .resumed
                        .is_some_and(|t| t.elapsed() < Duration::from_millis(500))
                    {
                        continue;
                    }
                    "key"
                }
                Ok(a) => return a,
            };
            match self.sleep(rx, reason) {
                Ok(a) => pending = a,
                Err(e) => eprintln!("ZERO power cancelled {e}"),
            }
        }
    }
}
