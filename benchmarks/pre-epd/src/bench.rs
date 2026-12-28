//! Reproducible input traces. Nothing in the policy can see a future request.
use crate::{
    Frames, Page, SIZE,
    cache::{Policy, Window},
    packed, render, sample,
};
use core::fmt::{self, Write};

pub const PING: u8 = 254;
pub const PONG: u64 = 0x494e4b;
const MONO: u8 = 128;
const N: usize = 240;
const WARM: usize = 16;

pub trait Device: Write {
    fn ticks(&self) -> u64;
    fn frequency(&self) -> u64;
    /// Synchronous. No caller may recycle the buffer before this returns.
    fn submit(&mut self, ticket: u8) -> u64;
}

pub fn consume(ticket: u8, frames: &Frames) -> Option<u64> {
    if ticket == PING {
        return Some(PONG);
    }
    let slot = (ticket & !MONO) as usize;
    if ticket & MONO != 0 {
        let offset = slot * packed::LEN;
        Some(packed::sample(
            frames.get(offset..offset + packed::LEN)?.try_into().ok()?,
        ))
    } else {
        let offset = slot * SIZE;
        Some(sample(frames.get(offset..offset + SIZE)?.try_into().ok()?))
    }
}

#[derive(Clone, Copy)]
pub enum Trace {
    Mixed,
    Forward,
    Reverse,
    Jump,
    Burst,
}
impl Trace {
    fn name(self) -> &'static str {
        match self {
            Self::Mixed => "mixed",
            Self::Forward => "forward",
            Self::Reverse => "reverse",
            Self::Jump => "jump",
            Self::Burst => "burst",
        }
    }
    pub fn page(self, i: usize) -> u32 {
        const OFFSET: [u32; 20] = [
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 13, 12, 13, 14, 15,
        ];
        let n = i as u32;
        match self {
            Self::Mixed => 1 + (n / 20) * 31 + OFFSET[i % 20],
            Self::Forward => 1 + n,
            Self::Reverse => 800 - n,
            Self::Jump => {
                let mut x = (n + 73).wrapping_mul(0x9e3779b9);
                x ^= x << 13;
                x ^= x >> 17;
                x ^= x << 5;
                1 + x % 1000
            }
            Self::Burst => 1 + (n / 8) * 29 + n % 8,
        }
    }
}

#[derive(Clone, Copy)]
pub struct Config {
    pub mono: bool,
    pub slots: usize,
    pub policy: Policy,
}
impl Config {
    fn ticket(self, slot: usize) -> u8 {
        slot as u8 | if self.mono { MONO } else { 0 }
    }
    pub fn fill(self, frames: &mut Frames, slot: usize, page: u32) {
        if self.mono {
            let offset = slot * packed::LEN;
            let dst = &mut frames[offset..offset + packed::LEN];
            packed::render(dst.try_into().expect("mono frame"), page);
        } else {
            let offset = slot * SIZE;
            let dst: &mut Page = (&mut frames[offset..offset + SIZE])
                .try_into()
                .expect("gray frame");
            render(dst, page);
        }
    }
}

#[derive(Default)]
struct Totals {
    lookup: u64,
    raster: u64,
    handoff: u64,
    background: u64,
    queue: u64,
}

fn run(d: &mut impl Device, frames: &mut Frames, trace: Trace, c: Config) -> fmt::Result {
    let freq = d.frequency();
    let ns = |ticks: u64| ticks * 1_000_000_000 / freq;
    let avg = |ticks: u64| ns(ticks) / N as u64;
    let mut cache = Window::new(c.slots, c.policy, 1024);
    let mut latency = [0; N];
    let mut totals = Totals::default();
    let mut digest = 0u64;
    let mut backlog = 0u64;
    for i in 0..N + WARM {
        if i == WARM {
            cache.reset_stats();
            backlog = 0;
        }
        let page = trace.page(i);
        let start = d.ticks();
        let turn = cache.turn(page);
        let selected = d.ticks();
        if !turn.hit {
            c.fill(frames, turn.slot, page);
        }
        let ready = d.ticks();
        let signature = d.submit(c.ticket(turn.slot));
        let ack = d.ticks();
        // Burst arrivals are modeled at 0.5ms intervals, then a 20ms gap.
        // Suppress speculative work while behind. Demand never skips a turn.
        if !matches!(trace, Trace::Burst) || backlog == 0 {
            while let Some((slot, p)) = cache.prefetch() {
                c.fill(frames, slot, p);
            }
        }
        let end = d.ticks();
        if i >= WARM {
            latency[i - WARM] = ack - start + backlog;
            totals.lookup += selected - start;
            totals.raster += ready - selected;
            totals.handoff += ack - ready;
            totals.background += end - ack;
            totals.queue += backlog;
            digest = digest.rotate_left(7) ^ signature;
        }
        if matches!(trace, Trace::Burst) {
            let gap = if i % 8 == 7 { freq / 50 } else { freq / 2000 };
            backlog = (backlog + end - start).saturating_sub(gap);
        }
    }
    latency.sort_unstable();
    let s = cache.stats;
    let pending = cache.pending();
    assert_eq!(s.used + s.wasted + pending, s.predicted);
    let bytes = c.slots * if c.mono { packed::LEN } else { SIZE };
    let work = totals.lookup + totals.raster + totals.handoff + totals.background;
    writeln!(
        d,
        "RESULT trace={} mode={} slots={} bpp={} bytes={bytes} turns={N} hits={} renders={} predicted={} used={} wasted={} pending={pending} p50_ns={} p95_ns={} p99_ns={} mean_work_ns={} lookup_ns={} raster_ns={} handoff_ns={} background_ns={} queue_ns={} digest={digest:016x}",
        trace.name(),
        c.policy.name(),
        c.slots,
        if c.mono { 1 } else { 8 },
        s.hits,
        s.renders,
        s.predicted,
        s.used,
        s.wasted,
        ns(latency[N / 2 - 1]),
        ns(latency[N * 95 / 100 - 1]),
        ns(latency[(N * 99).div_ceil(100) - 1]),
        avg(work),
        avg(totals.lookup),
        avg(totals.raster),
        avg(totals.handoff),
        avg(totals.background),
        avg(totals.queue)
    )
}

fn probes(d: &mut impl Device, frames: &mut Frames) -> fmt::Result {
    // Each probe gets independent warmup. The empty exchange bypasses sampling.
    const COUNT: usize = 96;
    for (label, op) in [
        ("ping", 0),
        ("gray_render", 1),
        ("mono_render", 2),
        ("gray_sample", 3),
        ("mono_sample", 4),
    ] {
        let mut lat = [0; COUNT];
        let c = Config {
            mono: op == 2 || op == 4,
            slots: 3,
            policy: Policy::Demand,
        };
        c.fill(frames, 0, 7);
        for i in 0..COUNT + 8 {
            let a = d.ticks();
            match op {
                0 => assert_eq!(d.submit(PING), PONG),
                1 | 2 => {
                    c.fill(core::hint::black_box(frames), 0, 1 + i as u32);
                    core::hint::black_box(&*frames);
                }
                _ => {
                    core::hint::black_box(
                        consume(c.ticket(0), core::hint::black_box(frames)).expect("slot"),
                    );
                }
            }
            let b = d.ticks();
            if i >= 8 {
                lat[i - 8] = b - a;
            }
        }
        lat.sort_unstable();
        let ns = |n: u64| n * 1_000_000_000 / d.frequency();
        writeln!(
            d,
            "PROBE op={label} p50_ns={} p95_ns={}",
            ns(lat[COUNT / 2 - 1]),
            ns(lat[(COUNT * 95).div_ceil(100) - 1])
        )?;
    }
    Ok(())
}

pub fn benchmark(d: &mut impl Device, frames: &mut Frames) -> fmt::Result {
    use Policy::*;
    use Trace::*;
    probes(d, frames)?;
    for policy in [Demand, Ahead, Adaptive] {
        run(
            d,
            frames,
            Mixed,
            Config {
                mono: false,
                slots: 3,
                policy,
            },
        )?;
    }
    // Rotate order across trace groups to reduce fixed policy position bias.
    let policies = [Demand, Ahead, Adaptive, Directional, Smart];
    for (group, trace) in [Mixed, Forward, Reverse, Jump, Burst]
        .into_iter()
        .enumerate()
    {
        for j in 0..policies.len() {
            let policy = policies[(j + group) % policies.len()];
            run(
                d,
                frames,
                trace,
                Config {
                    mono: true,
                    slots: 7,
                    policy,
                },
            )?;
        }
    }
    for slots in [3, 5, 7, 11, 21] {
        for policy in [Symmetric, Adaptive] {
            if slots == 7 && policy == Adaptive {
                continue;
            }
            run(
                d,
                frames,
                Mixed,
                Config {
                    mono: true,
                    slots,
                    policy,
                },
            )?;
        }
    }
    Ok(())
}
