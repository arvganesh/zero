"""Check the Bellatrix4 runtime watchdog with a deterministic QTest clock.

Each instance uses generated RAM, no drives and no executing guest CPU.
The first message is seeded before launch. Subsequent changes happen
with the virtual clock frozen between explicit QTest commands.
"""
import argparse
from contextlib import contextmanager
import json
import mmap
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import tempfile

from . import compare_bellatrix, watch_return as watch
from .watch_mailbox import NUMBER

START_NS, PERIOD_NS, RETRY_NS = 20_000_000, 30_000_000, 1_000_000
FULL = slice(watch.SLOT, watch.SLOT + 48)
READY = watch._words(NUMBER, True)
EMPTY = watch._words(NUMBER)


def _pulse(counter, nonce=NUMBER):
    return struct.pack("<4I", counter, counter ^ watch.MASK, nonce, nonce ^ watch.MASK)


STALE = watch._words(NUMBER - 1, True) + _pulse(19, NUMBER - 1)


def _controls():
    # Entries give the expected callback action and exact bytes *before*
    # that callback. Clear the old ready message after the first acceptance
    # to demonstrate that it cannot keep the watchdog alive by itself.
    start = ("accept", READY + _pulse(3))
    late = EMPTY + _pulse(3)
    torn = _pulse(3)[:4] + _pulse(4)[4:]
    return {
        "no_ack": [("expire", EMPTY + _pulse(1))],
        "missing": [("expire", READY + bytes(16))],
        "zero": [("expire", READY + _pulse(0))],
        "previous_attempt": [("expire", READY + _pulse(1, NUMBER - 1))],
        "stale": [start, ("expire", start[1])],
        "backwards": [start, ("expire", EMPTY + _pulse(2))],
        "half_range": [start, ("expire", EMPTY + _pulse(0x80000003))],
        "zero_after_wrap": [("accept", READY + _pulse(watch.MASK)), ("expire", EMPTY + _pulse(0))],
        "wrong_nonce": [start, ("expire", EMPTY + _pulse(4, NUMBER - 1))],
        "skip_wrap": [start, ("accept", EMPTY + _pulse(0x80000002)),
                      ("accept", EMPTY + _pulse(watch.MASK)), ("accept", EMPTY + _pulse(1)),
                      ("accept", late), ("expire", late)],
        "torn_completed": [("retry", READY + torn), ("accept", READY + _pulse(4)),
                           ("retry", EMPTY + _pulse(4)[:4] + _pulse(5)[4:]),
                           ("accept", EMPTY + _pulse(5)), ("expire", EMPTY + _pulse(5))],
    }


def _bit_errors():
    # Two set bits prevent a single mutation from producing a zero counter.
    valid = _pulse(6)
    for bit in range(128):
        data = bytearray(valid)
        data[bit // 8] ^= 1 << (bit % 8)
        # Only a torn counter/complement pair qualifies for one resample.
        yield bytes(data), bit < 64


@contextmanager
def _board(qemu, folder, mode):
    host, peer = socket.socketpair()
    args = [qemu, "-no-user-config", "-nodefaults", "-nic", "none", "-display", "none",
            "-S", "-m", "1G", "-accel", "qtest",
            "-M", "mt8113-bellatrix4,board=amaro,device-profile=production,memory-backend=ram",
            "-object", "memory-backend-file,id=ram,size=1G,mem-path=memory,share=on",
            "-bios", "loop.dtb", "-qmp", "stdio", "-action", "watchdog=reset",
            "-chardev", f"socket,id=step,fd={peer.fileno()}", "-qtest", "chardev:step",
            "-qtest-log", os.devnull]
    if mode != "off":
        args.extend(["-global", f"zero-boot-watch.timeout-ns={START_NS}",
                     "-global", f"zero-boot-watch.nonce={NUMBER}"])
    if mode == "live":
        args.extend(["-global", f"zero-boot-watch.interval-ns={PERIOD_NS}"])
    with (host, peer, host.makefile("rb") as lines,
          subprocess.Popen(args, cwd=folder, pass_fds=(peer.fileno(),), stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, bufsize=0) as vm):
        peer.close()
        host.settimeout(3)
        try:
            mon = watch.Monitor(vm, seconds=8)
            if mon.command("query-block") != [] or mon.command("query-status")["running"]:
                raise RuntimeError("Expected a diskless, stopped test board")

            def step(count, expected):
                host.sendall(f"clock_step {count}\n".encode())
                if lines.readline(80) != f"OK {expected}\n".encode():
                    raise RuntimeError("Unexpected QTest clock")

            yield mon, step
            # QTest's dummy vCPUs sometimes hang on QMP stop or quit on
            # macOS. Terminate this diskless subprocess *after* the last
            # counter check. Guest shutdown is outside this protocol test.
            vm.kill()
            if vm.wait(timeout=3) != -signal.SIGKILL:
                raise RuntimeError("QTest process exited unexpectedly")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=3)


def _check(mon, now, *, mode, check=0, decision=0, accepted=0, expired=False):
    state = mon.counters()
    state["pulses"] = mon.field("pulses")
    state["last-check-ns"] = mon.field("last-check-ns")
    expected = {
        "arms": int(mode != "off"), "resets": 1 + int(expired), "expirations": int(expired),
        "acks": int(accepted > 0), "pulses": accepted if mode == "live" else 0,
        "start-ns": 0, "reset-ns": check if expired else 0, "now-ns": now,
        "decision-ns": decision, "last-check-ns": check,
        "pending": not expired and (mode == "live" or mode == "boot" and not accepted),
    }
    if (state != expected or any(type(state[k]) is not type(v) for k, v in expected.items())
            or mon.watchdogs != int(expired) or mon.resets != int(expired)):
        raise RuntimeError(f"Unexpected QTest watchdog state {state}, expected {expected}")


def _instance(qemu, folder, memory, steps, mode="live"):
    memory[FULL] = STALE
    initial = {"off": STALE, "boot": EMPTY + STALE[32:], "live": EMPTY + bytes(16)}
    with _board(qemu, folder, mode) as (mon, step):
        if memory[FULL] != initial[mode]:
            raise RuntimeError("Stale mailbox not handled as requested")
        state = dict(mode=mode, accepted=0, decision=0)
        now, delay = 0, START_NS
        _check(mon, now, **state)
        for action, data in steps:
            memory[FULL] = data
            if now == 0:
                # Enable timers once. QTest has dummy CPUs and advances the
                # clock only when asked, so no stop/resume race is needed.
                mon.armed = True
                mon.command("cont")
            step(delay - 1, now + delay - 1)
            _check(mon, now + delay - 1, **state)
            mon.expect_watchdog = action == "expire"
            now += delay
            step(1, now)
            if action == "expire":
                # Drain asynchronous events before stopping after reset.
                while not mon.resets:
                    mon.event(mon.message())
                state["expired"] = True
            if mode != "off":
                state["check"] = now
                if not state["accepted"]:
                    state["decision"] = now
            if action == "accept":
                state["accepted"] += 1
            delay = RETRY_NS if action == "retry" else PERIOD_NS
            _check(mon, now, **state)
            if memory[FULL] != data or not mon.command("query-status")["running"]:
                raise RuntimeError("Mailbox changed unexpectedly or VM stopped")
        # A second deadline or an unintended reset must fail these controls.
        if mode == "live" and not state.get("expired"):
            raise RuntimeError("Missing terminal expiration")
        step(2 * PERIOD_NS, now + 2 * PERIOD_NS)
        _check(mon, now + 2 * PERIOD_NS, **state)
        return state["accepted"]


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    cases = {}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        compare_bellatrix.launcher(folder / "loop.dtb", high=True)
        with (folder / "memory").open("xb+") as ram:
            ram.truncate(1 << 30)
            with mmap.mmap(ram.fileno(), 0) as memory:
                def check(steps, mode="live"):
                    return _instance(qemu, folder, memory, steps, mode)
                check([("ignore", STALE)], "off")
                check([("accept", READY + STALE[32:])], "boot")
                for name, steps in _controls().items():
                    cases[name] = check(steps)
                errors = 0
                for damaged, retry in _bit_errors():
                    actions = ["retry", "expire"] if retry else ["expire"]
                    check([(action, READY + damaged) for action in actions])
                    check([("accept", READY + _pulse(3)),
                           *((action, EMPTY + damaged) for action in actions)])
                    errors += 1
    return dict(simulation="passed", synthetic=True, hardware_ready=False, attached_drives=0,
                disabled_preserved_memory=True, boot_only_preserved_pulse=True,
                stale_cleared_on_start=True, virtual_timeout_ns=START_NS, virtual_interval_ns=PERIOD_NS,
                retry_ns=RETRY_NS, cases=cases, single_bit_errors_expired=errors,
                runtime_bit_errors_expired=errors, repeated_expirations=0,
                instances=2 + len(cases) + 2 * errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
