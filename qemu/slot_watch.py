"""Observe the diskless RAM slot trial. Only the virtual watchdog may reset it."""
import re
import struct
import time

from . import boot_once_trial, commit_trial, high_trial, return_trial, usb_live

SELECTED = 0x4580001C - high_trial.RAM
WFE_LOOP = (0xD503205F, 0x17FFFFFF)


def _rom_pc(text):
    match = re.search(r"\bPC=([0-9a-fA-F]+)\b", text)
    return int(match[1], 16) if match else None


def _parked(monitor, text):
    # QEMU may sample WFE itself or the branch back to it. Require both
    # instructions in the immutable 64 KiB ROM. Never read guest MMIO.
    pc = _rom_pc(text)
    if pc is None or pc % 4:
        return False
    for address in (pc - 4, pc):
        if 0 <= address <= 0x10000 - 8:
            result = monitor.command("human-monitor-command",
                                     **{"command-line": f"xp /2wx {address:#x}"})
            match = re.fullmatch(r"\s*([\da-fA-F]+):\s*(0x[\da-fA-F]+)\s+(0x[\da-fA-F]+)\s*",
                                 result)
            if (match and int(match[1], 16) == address
                    and (int(match[2], 16), int(match[3], 16)) == WFE_LOOP):
                return True
    return False


def _stalled(memory, text, mode):
    pc = return_trial._regs(text).get(15, 0)
    if mode == "idle":
        # AArch32 reports the instruction following the sleeping WFI.
        if pc != high_trial.ENTRY + 4:
            return False
        addr, instruction = pc - 4, 0xE320F003
    elif mode == "late" and high_trial.ENTRY <= pc < 0x46200000 and not pc % 4:
        addr, instruction = pc, 0xEAFFFFFE  # ARM branch to itself
    else:
        return False
    return struct.unpack_from("<I", memory, addr - high_trial.RAM)[0] == instruction


def _wait_site(monitor, memory, mode):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        text = monitor.regs()
        if monitor.resets or monitor.expirations:
            raise RuntimeError("Watchdog expired before the trial wait site was observed")
        selected, = struct.unpack_from("<I", memory, SELECTED)
        if mode in ("park", "interrupt"):
            if selected == (3 if mode == "park" else 0) and _parked(monitor, text):
                return
        elif selected == 1 and _stalled(memory, text, mode):
            return
        time.sleep(.005)
    raise RuntimeError(f"Missing CPU evidence for {mode} trial")


def _home(console, count, *, recovered=False):
    for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                  f"PASS RAM shelf records={count}\n".encode()):
        console.expect(token)
    if recovered:
        console.expect(b"JOURNAL recovered book=1 generation=3\n")
        console.screen(2, 1, name="Home")
    else:
        console.screen(1, name="Home")


def observe(vm, uart, memory, folder, count, mode, checkpoint, *, progress=None):
    """Observe a single virtual machine from paused ROM entry through exit."""
    if progress is not None and mode != "late":
        raise ValueError("Progress rehearsal requires a late trial stall")
    if mode not in ("normal", "idle", "late", "park", "interrupt"):
        raise ValueError("Unknown RAM slot observation mode")
    monitor = boot_once_trial.Monitor(vm)
    qmp = monitor.command
    resets = int(mode in ("idle", "late", "interrupt"))
    if qmp("query-block") or qmp("query-status")["running"] or _rom_pc(monitor.regs()) != 0:
        raise RuntimeError("Expected diskless VM paused at ROM entry")
    monitor.verify(0)
    checkpoint("paused")
    uart.settimeout(10)
    console = commit_trial.Console(uart)
    screens = 0

    def capture(*, asleep=False):
        nonlocal screens
        frame = high_trial._screen(qmp, memory, folder / "screen.ppm", asleep=asleep)
        screens += 1
        return frame

    qmp("cont")
    if mode != "normal":
        if progress is not None:
            _home(console, count)
            progress.start(console, capture)
        elif mode == "late":
            _home(console, count)
            trial = [capture()]
            for page, key in ((1, b"r"), (2, b"n")):
                console.screen(page, key=key)
                trial.append(capture())
            if len({frame["panel_y4"] for frame in trial}) != 3:
                raise RuntimeError("Trial failed to show Home and two distinct pages")
        _wait_site(monitor, memory, mode)
        monitor.verify(0)
        if progress is not None:
            progress.stalled(capture)
        checkpoint(mode)
        console.quiet(.03)
        monitor.verify(0)

    if mode != "park":
        _home(console, count, recovered=progress is not None and progress.recovered)
        monitor.verify(resets)
        checkpoint("home")
        frames = [capture()]
        if progress is not None:
            frames.extend(progress.resume(qmp, console, capture))
        else:
            for page, marks, x, y in ((1, 0, 229, 504), (2, 0, 1050, 850), (2, 1, 1174, 76)):
                usb_live.tap(qmp, x, y)
                console.screen(page, marks)
                frames.append(capture())
        console.expect(b"POWER standby key\n", b"z")
        standby = capture(asleep=True)
        usb_live.tap(qmp, 1050, 850)
        console.expect(b"POWER resumed\n")
        awake = capture()
        if (awake != frames[-1]
                or len({f["panel_y4"] for f in (*frames, standby)}) != len(frames) + 1):
            raise RuntimeError("Stale display or wrong bookmarked page after wake")
        checkpoint("wake")
        console.expect(b"DONE micro\n", b"q")
        while qmp("query-status")["status"] != "shutdown":
            time.sleep(.01)
    monitor.verify(resets)
    qmp("quit")
    if vm.wait(timeout=3) or monitor.resets != resets or monitor.expirations != resets:
        raise RuntimeError("Unexpected simulator exit or reset after observation")
    return dict(resets=monitor.resets, expirations=monitor.expirations, screens=screens,
                parked=mode == "park", page=None if mode == "park" else 2,
                bookmarks=None if mode == "park" else 1, wake_restored=mode != "park")
