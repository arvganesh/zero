//! Opt-in Bellatrix simulator only. The ordinary Quit and fault paths
//! continue to power off. Only this sheet can request a restart.
use super::*;
#[path = "return_gesture.rs"]
mod gesture;
use gesture::{Decision, Gesture, HEIGHT, LEFT, TOP, WIDTH};

pub(super) fn hit(x: usize, y: usize) -> bool {
    (520..888).contains(&x) && (777..879).contains(&y)
}

pub(super) fn button(ink: &mut Ink) {
    ink.pill(531, 784, 346, 88, BLACK);
    ink.pill(534, 787, 340, 82, PAPER);
    ink.center(704, 840, BOLD, "Return to stock", BLACK);
}

fn draw(ink: &mut Ink, dark: bool, restarting: bool, unsaved: bool) {
    let (paper, text, secondary) = if dark {
        (BLACK, PAPER, 204)
    } else {
        (PAPER, BLACK, GRAY)
    };
    if restarting {
        ink.frame.fill(paper);
        ink.book(636, 712, 49, text);
        ink.center(636, 858, HEAD, "Restarting…", text);
        ink.center(
            636,
            939,
            LABEL,
            "Starting stock Linux in the simulator",
            secondary,
        );
        return;
    }
    for pixel in ink.frame.iter_mut() {
        *pixel = (*pixel >> 2) + if dark { 0 } else { 128 };
    }
    ink.rect(140, 558, 992, 580, text);
    ink.rect(144, 562, 984, 572, paper);
    ink.center(636, 660, SMALL, "ZERO   /   SIMULATOR", secondary);
    ink.center(636, 760, HEAD, "Return to stock?", text);
    ink.center(
        636,
        835,
        LABEL,
        "The simulator will restart in stock Linux.",
        text,
    );
    ink.center(
        636,
        885,
        LABEL,
        if cfg!(feature = "sim-live-journal") && unsaved {
            "Unsaved changes will be lost on restart."
        } else if cfg!(feature = "sim-live-journal") {
            "Only confirmed saves survive a restart."
        } else {
            "Reading progress from this session will be lost."
        },
        text,
    );
    let (x, y, w, h) = (LEFT as i32, TOP as i32, WIDTH as i32, HEIGHT as i32);
    let cancel = 1272 - x - w;
    ink.pill(cancel, y, w, h, text);
    ink.pill(cancel + 3, y + 3, w - 6, h - 6, paper);
    ink.center(cancel + w / 2, y + 65, BOLD, "Cancel", text);
    ink.pill(x, y, w, h, text);
    ink.center(x + w / 2, y + 65, BOLD, "Restart", paper);
}

fn present(device: &mut Reader, dark: bool, restarting: bool, unsaved: bool) {
    // SAFETY: the last Home or confirmation frame has finished. Only the
    // reader owns slot zero until accept submits it to the panel.
    let mut ink = Ink::new(unsafe { (&mut (&mut *FRAMES)[..SIZE]).try_into().unwrap() });
    draw(&mut ink, dark, restarting, unsaved);
    device.accept(0);
    device.complete();
}

pub(super) fn open(device: &mut Reader, dark: bool, states: &[State]) -> bool {
    let unsaved = cfg!(feature = "sim-live-journal") && states.iter().any(|s| s.read_only);
    present(device, dark, false, unsaved);
    let _ = writeln!(device, "RETURN confirm");
    let mut gesture = Gesture::default();
    loop {
        match gesture.input(power::input(device)) {
            Decision::Wait => {}
            Decision::Quit => return true,
            Decision::Cancel => {
                let _ = writeln!(device, "RETURN cancelled");
                return false;
            }
            Decision::Restart => {
                present(device, dark, true, unsaved);
                let _ = writeln!(device, "RETURN confirmed");
                let tag = crate::scheduler::RETURN_TAG;
                // SAFETY: reader-only, terminal SVC with two checked words.
                unsafe { asm!("svc #19", in("r0") tag, in("r1") !tag, options(noreturn)) }
            }
        }
    }
}
