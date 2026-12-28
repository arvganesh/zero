"""Rehearse ARM32 reader and kernel terminal faults in a disposable diskless VM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from unittest.mock import patch

from . import battery, fault_record, persistence, ram_map, ram_shelf

FAULTS = {
    "reader_udf": (b"U", "reader", 2),
    "reader_svc": (b"S", "reader", 5),
    "kernel_udf": (b"K", "kernel", 2),
    "uart_timeout": (b"T", "kernel", 7),
    "panel_exhaustion": (b"P", "panel", 2),
}

# These keys and console sentinels exist only in the disposable source copy.
INJECT = r'''
            if e <= 255 && matches!(e as u8, b'U' | b'S' | b'K' | b'T' | b'P') {
                crate::console("FAULT-ARMED\n");
                match e as u8 {
                    b'U' => unsafe { core::arch::asm!("udf #0", options(noreturn)) },
                    b'S' => unsafe { core::arch::asm!("svc #255", options(noreturn)) },
                    b'K' => crate::console("\x1e"),
                    b'T' => crate::console("\x1f"),
                    b'P' => {
                        for _ in 0..4 {
                            let result: u32;
                            unsafe { core::arch::asm!("svc #4", inout("r0") 0xdead_beefu32 => result,
                                                     out("r1") _, out("r2") _, options(nostack)) }
                            if result != u32::MAX { break }
                        }
                    }
                    _ => (),
                }
            }'''


def _replace(path, before, after):
    source = path.read_text()
    if source.count(before) != 1:
        raise RuntimeError("Missing or ambiguous fault rehearsal anchor")
    path.write_text(source.replace(before, after))


def _stage(build):
    base = Path(__file__).resolve().parents[1]
    files = ["Cargo.toml", "Cargo.lock", ".cargo/config.toml", "kernel.ld",
             "reader/Cargo.toml", "runtime/chapter.rs"]
    for pattern in ("src/**/*.rs", "src/**/*.S", "reader/src/**/*.rs"):
        files.extend(path.relative_to(base) for path in base.glob(pattern))
    for name in files:
        (build / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base / name, build / name)


def _diagnostic(build, atlas):
    _stage(build)
    read = "let e = power::input(device);"
    _replace(build / "src/bin/room.rs", read, read + INJECT)
    service = "pub(super) fn hwtcon_service(op: u32, generation: u32) -> u32 {"
    _replace(build / "src/bin/hwtcon.rs", service, service +
             '\n    if op == 0xdead_beef { unsafe { core::arch::asm!("udf #0", options(noreturn)) } }')
    scheduler = build / "src/bin/scheduler.rs"
    put = "fn put(byte: u32) {"
    _replace(scheduler, put, put + '\n    if byte == 30 { unsafe { asm!("udf #0", options(noreturn)) } }')
    # Keep the real register read and finite poll loop. Force only the test
    # byte to see a transmitter that never becomes ready.
    ready = "if unsafe { uart.add(5).read_volatile() } & 32 != 0"
    _replace(scheduler, ready + " {", ready + " && byte != 31 {")

    return _compile(build, atlas)


def _compile(build, atlas, *, features="ram-shelf"):
    target = build / "target"
    triple = "armv7a-none-eabi"
    subprocess.run(["cargo", "build", "--locked", "--offline", "--release", "--bin", "micro",
                    "--target", triple, "--features", features], cwd=build, timeout=90,
                   env=dict(os.environ, CARGO_TARGET_DIR=str(target.absolute()),
                            INKLAB_ATLAS=str(atlas.absolute())), check=True)
    return target / triple / "release/micro"


def _progress(serial, fault, state):
    """Require completed frames and complete checkpoints before injection."""
    lines = serial.splitlines(keepends=True)
    events = [line for line in lines if line.startswith(
        (b"INKSAVE1 ", b"ROOM ", b"FAULT-ARMED", b"DONE "))]
    expected = [b"INKSAVE1 0 1 1 0 0 0\n", b"ROOM Home page=1 ",
                b"INKSAVE1 0 1 1 1 0 0\n", b"ROOM Read page=1 "]
    if fault:
        expected.append(b"FAULT-ARMED\n")
        suffix = b"\n!S2/2\n" * 3 if fault == b"P" else b""
        if not serial.endswith(expected[-1] + suffix):
            raise RuntimeError("Missing terminal marker or output after fault injection")
    else:
        expected.extend([b"INKSAVE1 0 2 1 1 0 0\n", b"ROOM Read page=2 ", b"DONE micro\n"])
    if (b"PASS RAM shelf records=" not in serial or len(events) != len(expected)
            or any(not line.startswith(prefix) for line, prefix in zip(events, expected))):
        raise RuntimeError("Unexpected reader checkpoint sequence in fault rehearsal")
    for line in lines:
        state.consume(line)
    page = 1 if fault else 2
    if state.get(state.ids[0], None) != [page, 1, 1, 0]:
        raise RuntimeError("Unexpected persisted page in fault rehearsal")
    return page


def _exercise(args, folder, state, key=b"", task=None, code=None):
    cmd = [*args, "-nic", "none", "-display", "none", "-serial", "stdio"]
    rejected = None
    with tempfile.TemporaryDirectory(dir=folder) as tmp, patch.object(battery, "sample", return_value=0), \
            battery.monitor(cmd, Path(tmp)) as ram:
        if ram is None:
            raise RuntimeError("The fault rehearsal needs shared simulator RAM on macOS")
        try:
            with fault_record.watch(ram):
                # Queue another page and a clean quit. Neither should complete
                # after a terminal fault, even when QEMU exits successfully.
                vm = subprocess.run(cmd, input=b"r" + key + b"nq", timeout=15,
                                    capture_output=True, check=True)
        except RuntimeError as exc:
            if not key or not str(exc).startswith("Zero terminal fault in "):
                raise
            rejected = str(exc)
        with ram.open("rb") as stream:
            stream.seek(fault_record.OFFSET)
            record = fault_record.decode(stream.read(fault_record.SIZE))
    if key:
        generation = 3 if task == "panel" else 0
        if (not record or (record["task"], record["code"], record["generation"]) != (task, code, generation)
                or rejected != f"Zero terminal fault in {task} (generation {generation}): {record['cause']}"):
            raise RuntimeError("Terminal fault record or host detection mismatch")
    elif record is not None:
        raise RuntimeError("Unexpected fault on clean reader exit")
    page = _progress(vm.stdout, key, state)
    return dict(exit_status=vm.returncode, host_rejected=bool(rejected), record=record, final_page=page)


def run():
    import amaro

    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp, tempfile.TemporaryDirectory() as build, \
            patch.dict(os.environ, CARGO_NET_OFFLINE="true"):
        folder = Path(tmp).absolute()
        with persistence.profile(folder / "profile") as state:
            args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF[:1],
                                      ram_shelf=True, state=state)
            normal = folder / "reader.elf"
            sha = hashlib.sha256(normal.read_bytes()).hexdigest()
            cases = {"baseline": _exercise(args, folder, state)}
            diagnostic = _diagnostic(Path(build), amaro.OUT / "room.atlas")
            image = diagnostic.read_bytes()
            ram_map.validate((folder / "tree.dtb").read_bytes(), image,
                             (folder / "shelf.bin").stat().st_size)
            diag_sha = hashlib.sha256(image).hexdigest()
            original = ram_shelf._loader(normal)[1]
            if sha == diag_sha or args.count(original) != 1:
                raise RuntimeError("Expected a separate diagnostic ELF and one reader loader")
            args[args.index(original)] = ram_shelf._loader(diagnostic)[1]
            cases["diagnostic_control"] = _exercise(args, folder, state)
            for name, fault in FAULTS.items():
                cases[name] = _exercise(args, folder, state, *fault)
            if hashlib.sha256(normal.read_bytes()).hexdigest() != sha:
                raise RuntimeError("Reader snapshot changed during fault rehearsal")
    return dict(simulation="passed", hardware_ready=False, reader_sha256=sha,
                diagnostic_sha256=diag_sha, cases=cases)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(run(), indent=2))
