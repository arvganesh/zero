//! The virtual board supports Linux suspend-to-idle. Do not opt a physical
//! board into system sleep without a verified wake path.
use std::{
    fs, io,
    sync::{
        mpsc::{self, Receiver, RecvTimeoutError},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};

const DEFAULT_IDLE: u64 = 120;
const POWER: &str = "/sys/power";

pub struct Power {
    last: Arc<Mutex<Instant>>,
    manual: mpsc::Sender<Instant>,
}

impl Power {
    pub fn input(&self, now: Instant, sleep: bool) {
        // Normal page turns update one timestamp. Only an explicit sleep
        // request needs to wake the worker or allocate a channel message.
        *self.last.lock().unwrap() = now;
        if sleep {
            let _ = self.manual.send(now);
        }
    }
}

fn remaining(delay: Duration, now: Instant, input: Instant, retry: Instant) -> Duration {
    delay.saturating_sub(now.saturating_duration_since(input.max(retry)))
}

fn timeout(cmdline: &str) -> Duration {
    let seconds = cmdline
        .split_whitespace()
        .find_map(|arg| arg.strip_prefix("zero.idle="))
        .and_then(|s| s.parse::<u64>().ok())
        .filter(|&n| n <= 86400)
        .unwrap_or(DEFAULT_IDLE);
    Duration::from_secs(seconds)
}

fn value(name: &str) -> io::Result<String> {
    Ok(fs::read_to_string(format!("{POWER}/{name}"))?
        .trim()
        .to_owned())
}

fn wake_inputs() -> io::Result<usize> {
    let mut count = 0;
    for item in fs::read_dir("/sys/class/input")? {
        let item = item?;
        if !item.file_name().as_encoded_bytes().starts_with(b"event") {
            continue;
        }
        let parent = item.path().join("device/device");
        if fs::read_to_string(parent.join("power/wakeup"))?.trim() != "enabled" {
            return Err(io::Error::other("input wake disabled"));
        }
        count += 1;
    }
    if count < 2 {
        return Err(io::Error::other("need keyboard and tablet wake"));
    }
    Ok(count)
}

pub fn start() -> Option<Power> {
    let delay = timeout(&fs::read_to_string("/proc/cmdline").unwrap_or_default());
    if delay.is_zero() {
        println!("ZERO pm disabled");
        return None;
    }
    let (tx, rx) = mpsc::channel();
    let last = Arc::new(Mutex::new(Instant::now()));
    let worker = last.clone();
    // Keep blocking sysfs accesses and wakeup_count waits off the input path.
    thread::spawn(move || {
        if let Err(e) = manage(delay, rx, worker) {
            eprintln!("ZERO pm idle-only: {e}");
        }
    });
    Some(Power { last, manual: tx })
}

fn manage(delay: Duration, rx: Receiver<Instant>, last: Arc<Mutex<Instant>>) -> io::Result<()> {
    if fs::read("/proc/device-tree/compatible")?
        .split(|c| *c == 0)
        .all(|c| c != b"linux,dummy-virt")
        || !value("state")?.split_whitespace().any(|s| s == "freeze")
    {
        return Err(io::Error::other("unsupported board or sleep state"));
    }
    let inputs = wake_inputs()?;
    println!(
        "ZERO pm armed idle_s={} wake_inputs={inputs}",
        delay.as_secs()
    );
    let mut last_wake: Option<Instant> = None;
    let mut retry = Instant::now();
    let latest = || *last.lock().unwrap();
    loop {
        let pending = remaining(delay, Instant::now(), latest(), retry);
        let (reason, snapshot) = match rx.recv_timeout(pending) {
            // A wake key can be delivered just before or after sysfs returns.
            Ok(t)
                if last_wake.is_some_and(|wake| {
                    t.saturating_duration_since(wake) < Duration::from_millis(500)
                }) =>
            {
                continue
            }
            Ok(t) => ("key", t),
            Err(RecvTimeoutError::Timeout) => {
                let t = latest();
                if !remaining(delay, Instant::now(), t, retry).is_zero() {
                    continue;
                }
                ("idle", t)
            }
            Err(RecvTimeoutError::Disconnected) => return Ok(()),
        };
        // Back off for a full interval if the kernel refuses a transition.
        retry = Instant::now();
        wake_inputs()?;
        let count = value("wakeup_count")?;
        // Recheck after the blocking read. The kernel then rejects a stale
        // count or aborts the transition on a new wake event.
        if latest() != snapshot {
            continue;
        }
        if let Err(e) = fs::write(format!("{POWER}/wakeup_count"), count) {
            if matches!(e.raw_os_error(), Some(16 | 22)) {
                println!("ZERO pm cancelled by activity");
                continue;
            }
            return Err(e);
        }
        println!("ZERO pm sleep reason={reason}");
        if let Err(e) = fs::write(format!("{POWER}/state"), "freeze") {
            if e.raw_os_error() == Some(16) {
                println!("ZERO pm busy");
                continue;
            }
            return Err(e);
        }
        retry = Instant::now();
        last_wake = Some(retry);
        println!(
            "ZERO pm resumed irq={} success={} fail={}",
            value("pm_wakeup_irq").unwrap_or_default(),
            value("suspend_stats/success")?,
            value("suspend_stats/fail")?
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn activity_postpones_sleep_and_failures_back_off() {
        let start = Instant::now();
        let delay = Duration::from_secs(120);
        let now = start + delay;
        let recent = now - Duration::from_secs(1);
        assert_eq!(remaining(delay, now, start, start), Duration::ZERO);
        assert_eq!(remaining(delay, now, recent, start).as_secs(), 119);
        assert_eq!(remaining(delay, now, start, now), delay);
    }

    #[test]
    fn bounded_policy() {
        for (line, n) in [
            ("", 120),
            ("zero.idle=0", 0),
            ("zero.idle=2 other", 2),
            ("zero.idle=-1", 120),
            ("zero.idle=86401", 120),
            ("xzero.idle=4", 120),
        ] {
            assert_eq!(timeout(line).as_secs(), n);
        }
    }
}
