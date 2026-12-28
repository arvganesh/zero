"""Rehearse a USB task timeout after DONE, before the virtual reader publishes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile

from . import fault_trial, ram_map, ram_shelf, usb_books, usb_live

DMA, DMA_SIZE = 0x42000000, 65536


def _inject(build):
    """Instrument a disposable tree. Leave IRQ delivery and recovery untouched."""
    fault_trial._stage(build)
    src = build / "src/bin"
    scheduler = src / "scheduler.rs"
    fault_trial._replace(scheduler, "const USB_TICKS: u64 = 70 * super::irq32::SECOND as u64;",
                         "const USB_TICKS: u64 = super::irq32::SECOND as u64;")
    stop = "let _ = super::usb_ecm::stop();"
    fault_trial._replace(scheduler, stop, r'''
            if id == 4 && reason == 6 {
                for &byte in b"USB watchdog task=4 reason=6\n" { put(byte as u32); }
            }
            ''' + stop)
    # Seed even the unused tail, so clearing just the submitted bytes fails.
    append = "receive(slot, Some(payload), attachment)"
    fault_trial._replace(src / "usb_shelf.rs", append, "slot.fill(0xa5);\n    " + append)
    # The startup transfer must still work. The append task has validated the
    # complete candidate and acknowledged it, but has yet to quiesce the DMA.
    done = "if done {\n            return Some(());"
    fault_trial._replace(src / "usb_shelf.rs", done, '''
        if done && current.is_some() {
            loop { core::hint::spin_loop(); }
        }
        ''' + done)
    # Exercise the syscall directly, independent of the UI's one-shot guard.
    # Once both calls have returned, test the real parser on the retired bank.
    failed = "if status != 1 {"
    fault_trial._replace(src / "ram_shelf.rs", failed, failed + r'''
            let again: u32;
            unsafe { core::arch::asm!("svc #18", out("r0") again, out("r1") _, options(nostack)) };
            let bank = unsafe { core::slice::from_raw_parts(APPEND_BASE as *const u8, CAPACITY) };
            if status == 0 && again == 0 && Self::parse(bank).is_none() {
                crate::console("USB repeat denied and candidate rejected\n");
            }''')


def _diagnostic(build, atlas):
    _inject(build)
    target = build / "target"
    triple = "armv7a-none-eabi"
    subprocess.run(["cargo", "build", "--locked", "--offline", "--release", "--bin", "micro",
                    "--target", triple, "--features", "bellatrix-reader"], cwd=build, timeout=90,
                   env=dict(os.environ, CARGO_TARGET_DIR=str(target.absolute()),
                            INKLAB_ATLAS=str(atlas.absolute())), check=True)
    return target / triple / "release/micro"


def _exercise(folder, args, candidate):
    original = usb_live.prefix(candidate, 1)

    def interact(qmp, link, uart, console, verify_clear):
        def expect(prefix, key=b""):
            if key:
                uart.sendall(key)
            line = console.readline(512).decode().strip()
            if not line.startswith(prefix):
                raise RuntimeError(f"Expected {prefix!r}, got {line!r}")
            return line

        def memory(address, size):
            path = (folder / "bank.bin").absolute()
            qmp("pmemsave", val=address, size=size, filename=str(path))
            return path.read_bytes()

        def panel():
            path = (folder / "page.ppm").absolute()
            qmp("screendump", filename=str(path), format="ppm")
            return path.read_bytes()

        expect("ROOM Read page=1 ", b"r")
        expect("ROOM Read page=2 ", b"n")
        marked = expect("ROOM Read page=2 ", b"b")
        if " marks=1 " not in marked or not marked.endswith(" book=1"):
            raise RuntimeError("Missing original bookmark")
        page = panel()
        expect("ROOM Home page=2 ", b"h")
        if panel() == page:
            raise RuntimeError("Virtual panel did not leave the marked page")
        expect("USB receiving books=1", b"U")
        usb_books.transfer(link, candidate, append=True)
        # Pause virtual time only while sampling RAM. A timeout before DONE,
        # or an already-clean DMA buffer, does not exercise this fault.
        qmp("stop")
        bank = memory(ram_map.APPEND_START, ram_shelf.CAPACITY)
        if bank[:len(candidate)] != candidate:
            raise RuntimeError("Expected the complete candidate before timeout")
        if bank[len(candidate):] != b"\xa5" * (ram_shelf.CAPACITY - len(candidate)):
            raise RuntimeError("Expected the seeded candidate tail before timeout")
        if not any(memory(DMA, DMA_SIZE)):
            raise RuntimeError("Expected live DMA buffers before timeout")
        qmp("cont")
        expect("USB watchdog task=4 reason=6")
        expect("USB repeat denied and candidate rejected")
        expect("USB transfer failed books=1")
        expect("ROOM Home page=2 ")
        verify_clear(DMA, DMA_SIZE)
        verify_clear(ram_map.APPEND_START, ram_shelf.CAPACITY)
        if expect("ROOM Read page=", b"Ur") != marked or panel() != page:
            raise RuntimeError("Reader lost page or bookmark after timeout")
        expect("ROOM Library books=1 ", b"l")
        if select.select([link], [], [], 0)[0]:
            raise RuntimeError("Retired USB service sent a second response")
        if memory(ram_map.SHELF_START, len(original)) != original:
            raise RuntimeError("Original shelf changed after timeout")

    usb_books.observe(folder, args, original, on_home=interact)


def run(folder, qemu):
    import amaro
    args, candidate, kernel = usb_books.prepare(folder, qemu, amaro.DEMO_SHELF[:2], power=True)
    normal = folder / "usb.elf"
    sha = hashlib.sha256(kernel).hexdigest()
    # Same data and unmodified reader must successfully open the addition.
    control = usb_live.exercise(folder, args, candidate, 1, touch=False)
    with tempfile.TemporaryDirectory() as tmp:
        diagnostic = _diagnostic(Path(tmp), amaro.OUT / "room.atlas")
        image = diagnostic.read_bytes()
        ram_map.validate((folder / "tree.dtb").read_bytes(), image, len(candidate),
                         bellatrix=True, usb=True, power=True)
        diag_sha = hashlib.sha256(image).hexdigest()
        loader = ram_shelf._loader(normal)[1]
        if sha == diag_sha or args.count(loader) != 1:
            raise RuntimeError("Expected distinct builds and a single USB reader loader")
        args[args.index(loader)] = ram_shelf._loader(diagnostic)[1]
        _exercise(folder, args, candidate)
        if hashlib.sha256(normal.read_bytes()).hexdigest() != sha:
            raise RuntimeError("Production reader changed during watchdog rehearsal")
    return dict(simulation="passed", hardware_ready=False, reader_sha256=sha,
                diagnostic_sha256=diag_sha, control_opened=control["new_book_open"],
                watchdog_task=4, watchdog_reason=6, budget_ms=1000,
                candidate_bytes=len(candidate), candidate_mountable=False, second_import=False,
                original_unchanged=True, original_page=2, original_marks=1, panel_restored=True,
                scratch_verified_bytes=DMA_SIZE, cleared_candidate_bytes=ram_shelf.CAPACITY,
                resets=0, block_devices=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(Path(work), opts.qemu), indent=2))
