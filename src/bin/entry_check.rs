//! Shared by the isolated probe and the real ARM32 reader before BSS initialization.
use super::ao5_fdt;

#[unsafe(no_mangle)]
unsafe extern "C" fn verify_handoff(ptr: *const u8, size: usize) -> u32 {
    // SAFETY: entry_guard checked the pointer and length against the QEMU
    // DTB slot. Only CPU0 runs. No other code can mutate the loaded blob.
    let tree = unsafe { core::slice::from_raw_parts(ptr, size) };
    if ao5_fdt::validate(tree).is_none() {
        return 7;
    }
    let hz: u32;
    // SAFETY: the QEMU EL2 stub grants SVC access to the architected timer.
    unsafe { core::arch::asm!("mrc p15, 0, {}, c14, c0, 0", out(reg) hz, options(nomem, nostack)) };
    if hz != 13_000_000 {
        return 8;
    }
    0
}
