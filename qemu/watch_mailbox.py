"""Exercise the QEMU timer directly using only generated RAM and no attached drive.

Use a fresh virtual machine for each bit. The CPU runs an inert RAM loop,
so an expiration cannot be a reset requested by guest software.
"""
import argparse
import json
import mmap
from pathlib import Path
import struct
import subprocess
import tempfile
import time

from . import compare_bellatrix, watch_return as watch

NS = 20_000_000
NUMBER = 0x659bb21f


def _instance(qemu, folder, memory, response, *, enabled, accept):
    # Deliberately leave a completed response from an earlier attempt.
    # It must disappear when enabled and remain untouched when disabled.
    stale = watch._words(NUMBER - 1, True)
    memory[watch.SLOT:watch.SLOT+32] = stale
    pos = watch.high.ENTRY - watch.high.RAM
    memory[pos:pos+4] = watch.cold.ENTRY_SPIN
    cmd = [qemu, "-no-user-config", "-nodefaults", "-nic", "none", "-display", "none",
           "-S", "-m", "1G", "-accel", "tcg,thread=multi",
           "-M", "mt8113-bellatrix4,board=amaro,device-profile=production,memory-backend=ram",
           "-object", "memory-backend-file,id=ram,size=1G,mem-path=memory,share=on",
           "-bios", "loop.dtb", "-qmp", "stdio", "-action", "watchdog=reset"]
    if enabled:
        cmd.extend(["-global", f"zero-boot-watch.timeout-ns={NS}",
                    "-global", f"zero-boot-watch.nonce={NUMBER}"])
    with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
        try:
            mon = watch.Monitor(vm, seconds=5)
            qmp = mon.command
            if qmp("query-block") or qmp("query-status")["running"]:
                raise RuntimeError("Unexpected storage or startup")
            start = mon.counters()
            if enabled:
                watch._initial(start)
            elif start["pending"] or start["arms"]:
                raise RuntimeError("Timer unexpectedly armed by default")
            if memory[watch.SLOT:watch.SLOT+32] != (watch._words(NUMBER) if enabled else stale):
                raise RuntimeError("Initial mailbox mismatch")
            if enabled:
                memory[watch.SLOT:watch.SLOT+32] = response
            expiry = int(enabled and not accept)
            mon.expect_watchdog = bool(expiry)
            mon.armed = True
            qmp("cont")
            # Give any incorrect rearm time to cause a second watchdog action.
            # Reading QOM also drains asynchronous QMP events, including RESET.
            while (mon.field("now-ns") - mon.field("reset-ns") < 2 * NS or
                   mon.resets < expiry):
                if time.monotonic() >= mon.deadline:
                    raise TimeoutError("No stable watchdog decision before the test deadline")
                time.sleep(.004)
            qmp("stop")
            end = mon.counters()
            if (end["pending"] or end["arms"] != int(enabled) or end["resets"] != expiry + 1
                    or end["acks"] != int(accept) or end["expirations"] != expiry
                    or mon.watchdogs != expiry or mon.resets != expiry
                    or end["now-ns"] - end["reset-ns"] < 2 * NS
                    or enabled and end["decision-ns"] < start["start-ns"] + NS
                    or not enabled and memory[watch.SLOT:watch.SLOT+32] != stale
                    or memory[pos:pos+4] != watch.cold.ENTRY_SPIN):
                raise RuntimeError("Unexpected boot watchdog decision or rearm")
            mon.finished = True
            qmp("quit")
            if vm.wait(timeout=5):
                raise RuntimeError("Test VM did not exit cleanly")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=5)


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    response = watch._words(NUMBER, True)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        compare_bellatrix.launcher(folder / "loop.dtb", high=True)
        with (folder / "memory").open("xb+") as ram:
            ram.truncate(1 << 30)
            with mmap.mmap(ram.fileno(), 0) as memory:
                def check(data, *, enabled=True, accept=False):
                    _instance(qemu, folder, memory, data, enabled=enabled, accept=accept)
                check(response, enabled=False)
                check(response, accept=True)
                check(watch._words(NUMBER))
                check(watch._words(NUMBER - 1, True))
                for bit in range(8 * len(response)):
                    damaged = bytearray(response)
                    damaged[bit // 8] ^= 1 << (bit % 8)
                    check(damaged)
    return dict(simulation="passed", synthetic=True, hardware_ready=False, attached_drives=0,
                disabled_preserved_memory=True, stale_cleared_on_start=True,
                valid_accepted=True, missing_expired=True, previous_attempt_expired=True,
                single_bit_errors_expired=len(response)*8, virtual_interval_ns=NS,
                repeated_expirations=0, instances=4 + len(response)*8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
