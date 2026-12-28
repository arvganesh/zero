#![no_main]
#![no_std]
//! QEMU virt only. No physical controller, waveform or hardware timing model.

use core::arch::{asm, global_asm};
use core::fmt::Write;
use core::hint::black_box;
use inklab_panel::touch::{AxisRange, TouchMap};
use inklab_panel::{Error, Format, Layout, Rect, Rotation, Source, blit};

#[cfg(target_arch = "aarch64")]
global_asm!(
    ".section .boot,\"ax\"",
    ".global _start",
    "_start:",
    "msr daifset, #15",
    "ldr x0, =0x40800000",
    "mov sp, x0",
    "mov x0, #0x300000",
    "msr cpacr_el1, x0",
    "isb",
    "bl boot",
);

#[cfg(target_arch = "arm")]
global_asm!(
    ".section .boot,\"ax\"",
    ".arm",
    ".global _start",
    "_start:",
    "cpsid if",
    "ldr sp, =0x40800000",
    "bl boot",
);

struct Uart;
impl Write for Uart {
    fn write_str(&mut self, text: &str) -> core::fmt::Result {
        for b in text.bytes() {
            // SAFETY: QEMU virt PL011 UARTDR, no MMU, one CPU.
            unsafe { (0x0900_0000 as *mut u32).write_volatile(b as u32) };
        }
        Ok(())
    }
}

fn stop() -> ! {
    // SAFETY: QEMU virt PSCI SYSTEM_OFF via HVC. ARM encoding is HVC #0.
    unsafe {
        #[cfg(target_arch = "aarch64")]
        asm!("hvc #0", in("x0") 0x84000008u32);
        #[cfg(target_arch = "arm")]
        asm!(".inst 0xe1400070", in("r0") 0x84000008u32);
    }
    loop {
        core::hint::spin_loop()
    }
}

#[panic_handler]
fn fail(_: &core::panic::PanicInfo) -> ! {
    let _ = writeln!(Uart, "FAIL panel");
    stop()
}

const CAP: usize = 1280 * 1696;
const PAD: u8 = 0xa5;
const PATCH: Rect = Rect {
    x: 13,
    y: 203,
    width: 907,
    height: 317,
};

fn pattern(byte: usize, y: usize) -> u8 {
    ((byte * 73 + y * 29) ^ (y >> 3)) as u8
}

fn check(width: usize, height: usize, src: &mut [u8], dst: &mut [u8]) {
    let out = Layout::aligned_gray(width, height, 64).unwrap();
    assert_eq!(out.pitch, 1280);
    let mono = Layout {
        width,
        height,
        pitch: 160,
    };
    let dst = &mut dst[..out.bytes(Format::Gray8).unwrap()];
    dst.fill(PAD);
    for (y, row) in src[..mono.bytes(Format::MonoMsb).unwrap()]
        .chunks_exact_mut(mono.pitch)
        .enumerate()
    {
        for (i, b) in row.iter_mut().enumerate() {
            *b = pattern(i, y);
        }
    }
    // Full packed image, then a gray patch. Reuse the source only after blit.
    for partial in [false, true] {
        let (layout, format, region) = if partial {
            for (y, row) in src.chunks_exact_mut(out.pitch).take(height).enumerate() {
                for (x, b) in row.iter_mut().enumerate() {
                    *b = (1 + (x * 7 + y * 11) % 254) as u8;
                }
            }
            (out, Format::Gray8, PATCH)
        } else {
            (mono, Format::MonoMsb, out.full())
        };
        let source = Source {
            pixels: src,
            layout,
            format,
        };
        assert_eq!(blit(source, dst, out, region, Rotation::R0), Ok(region));
        // Check every pixel, including prior pixels outside the patch and row padding.
        let mut hash = 0x811c9dc5u32;
        for (y, row) in dst.chunks_exact(out.pitch).enumerate() {
            for (x, &b) in row.iter().enumerate() {
                let expected = if x >= width {
                    PAD
                } else if partial
                    && (PATCH.x..PATCH.x + PATCH.width).contains(&x)
                    && (PATCH.y..PATCH.y + PATCH.height).contains(&y)
                {
                    (1 + (x * 7 + y * 11) % 254) as u8
                } else {
                    255 * ((pattern(x / 8, y) >> (7 - x % 8)) & 1)
                };
                assert_eq!(b, expected);
                hash = (hash ^ b as u32).wrapping_mul(0x01000193);
            }
        }
        let phase = if partial { "partial" } else { "full" };
        writeln!(
            Uart,
            "CHECK {width}x{height} pitch={} {phase} fnv32={hash:08x}",
            out.pitch
        )
        .unwrap();
    }
}

fn check_touch(width: usize, height: usize, interior: [(usize, usize); 4]) {
    // Synthetic inclusive ranges only. Unequal spans and nonzero minima
    // distinguish the axes. (1008, 3103) lies at 1/4 X and 1/2 Y.
    let x = AxisRange {
        min: -16,
        max: 4080,
    };
    let y = AxisRange { min: 31, max: 6175 };
    let corners = [
        (0, 0),
        (width - 1, 0),
        (width - 1, height - 1),
        (0, height - 1),
    ];
    let raw = [
        (x.min, y.min),
        (x.max, y.min),
        (x.max, y.max),
        (x.min, y.max),
    ];
    let invalid = [
        (x.min - 1, 3103),
        (x.max + 1, 3103),
        (1008, y.min - 1),
        (1008, y.max + 1),
    ];
    let mut passed = 0usize;
    for (turns, rotation) in [Rotation::R0, Rotation::R90, Rotation::R180, Rotation::R270]
        .into_iter()
        .enumerate()
    {
        let map = TouchMap::new(
            black_box(x),
            black_box(y),
            width,
            height,
            black_box(rotation),
        )
        .unwrap();
        let sample = |(u, v)| map.map(black_box(u), black_box(v));
        for (i, point) in raw.into_iter().enumerate() {
            assert_eq!(sample(point), Ok(corners[(i + turns) % 4]));
            passed += 1;
        }
        assert_eq!(sample((1008, 3103)), Ok(interior[turns]));
        passed += 1;
        for point in invalid {
            assert_eq!(sample(point), Err(Error::Region));
            passed += 1;
        }
    }
    writeln!(
        Uart,
        "CHECK touch {width}x{height} synthetic rotations=4 samples={passed}"
    )
    .unwrap();
}

#[unsafe(no_mangle)]
extern "C" fn boot() -> ! {
    static mut SRC: [u8; CAP] = [0; CAP];
    static mut DST: [u8; CAP] = [0; CAP];
    let (src_ptr, dst_ptr) = (&raw mut SRC, &raw mut DST);
    // SAFETY: single entry, one CPU, interrupts masked, distinct ELF allocations.
    let (src, dst) = unsafe { (&mut *src_ptr, &mut *dst_ptr) };
    check(1264, 1680, src, dst);
    check(1272, 1696, src, dst);
    // Round to the nearest pixel (half up) before applying clockwise rotation.
    check_touch(
        1264,
        1680,
        [(316, 840), (631, 420), (947, 839), (632, 1259)],
    );
    check_touch(
        1272,
        1696,
        [(318, 848), (635, 424), (953, 847), (636, 1271)],
    );
    writeln!(Uart, "PASS panel bits={}", usize::BITS).unwrap();
    stop()
}
