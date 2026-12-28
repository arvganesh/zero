//! Single-threaded, import-free Wasm API for the offline reader. The browser
//! owns its page canvases. Only policy state and one 1-bit preview live here.
use crate::{
    cache::{Policy, Window},
    packed,
};
use core::cell::RefCell;

struct SingleThread<T>(RefCell<T>);
// SAFETY: wasm32 build has no atomics or host imports, hence no concurrent or
// reentrant calls. Never expose mutable Rust references through this interface.
unsafe impl<T> Sync for SingleThread<T> {}
#[cfg(target_feature = "atomics")]
compile_error!("Reader ABI requires single-threaded Wasm");

static STATE: SingleThread<Window> =
    SingleThread(RefCell::new(Window::new(7, Policy::Adaptive, 1)));
static MONO: SingleThread<packed::Mono> = SingleThread(RefCell::new([0; packed::LEN]));

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

#[unsafe(no_mangle)]
pub extern "C" fn reset(slots: usize, mode: u32, pages: u32) {
    let p = match mode {
        0 => Policy::Demand,
        1 => Policy::Ahead,
        2 => Policy::Adaptive,
        3 => Policy::Symmetric,
        4 => Policy::Directional,
        5 => Policy::Smart,
        _ => unreachable!(),
    };
    *STATE.0.borrow_mut() = Window::new(slots, p, pages);
}
#[unsafe(no_mangle)]
pub extern "C" fn turn(page: u32) -> usize {
    let t = STATE.0.borrow_mut().turn(page);
    t.slot | (usize::from(t.hit) << 8)
}
#[unsafe(no_mangle)]
pub extern "C" fn candidate() -> u32 {
    STATE.0.borrow().candidate().unwrap_or(0)
}
#[unsafe(no_mangle)]
pub extern "C" fn prefetch() -> i32 {
    STATE
        .0
        .borrow_mut()
        .prefetch()
        .map_or(-1, |(slot, _)| slot as i32)
}
#[unsafe(no_mangle)]
pub extern "C" fn resident(slot: usize) -> u32 {
    let (p, spec) = STATE.0.borrow().resident(slot);
    p | (u32::from(spec) << 31)
}
#[unsafe(no_mangle)]
pub extern "C" fn stats(index: usize) -> u32 {
    let w = STATE.0.borrow();
    let s = w.stats;
    [
        s.turns,
        s.hits,
        s.renders,
        s.predicted,
        s.used,
        s.wasted,
        w.pending(),
    ][index]
}
#[unsafe(no_mangle)]
pub extern "C" fn fixture(page: u32) -> *const u8 {
    let mut dst = MONO.0.borrow_mut();
    packed::render(&mut dst, page);
    dst.as_ptr()
}
