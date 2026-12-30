"""Compare ARM32 reader work and scanout. Run python3 -m qemu.reader_trace from InkLab."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import tempfile

import amaro
from qemu.test_native_faults import DTS

# Open, turn, mark, navigate, reflow, repeat in dark mode, then resume by touch.
ACTIONS = ["start", *"rnnbcjt+tprn-dnpbcjthtrnb+nn-ptdh", "tap", *"nph"]


def trace(vm, uart, frame):
    def qmp(command, **arguments):
        print(json.dumps(dict(execute=command, arguments=arguments)), file=vm.stdin, flush=True)
        while True:
            reply = json.loads(vm.stdout.readline())
            if "error" in reply:
                raise RuntimeError(reply["error"])
            if "return" in reply:
                return reply["return"]

    if "QMP" not in json.loads(vm.stdout.readline()):
        raise RuntimeError("Expected QMP greeting")
    qmp("qmp_capabilities")
    frames = []
    with uart.makefile("rb") as console:
        for action in ACTIONS:
            if action == "tap":
                coords = [dict(type="abs", data=dict(axis=axis, value=value * 32767 // size))
                          for axis, value, size in (("x", 220, 1272), ("y", 497, 1696))]
                for down in (True, False):
                    qmp("input-send-event", events=coords + [
                        dict(type="btn", data=dict(button="left", down=down))])
            elif action != "start":
                uart.sendall(action.encode())
            line = console.readline()
            while action == "start" and line.startswith(b"PASS "):
                line = console.readline()
            if not line.startswith(b"ROOM "):
                raise RuntimeError(f"Unexpected response after {action}: {line!r}")
            # Read the counter only at the ends. Per-frame serial notifications
            # can precede the guest returning to its input wait by a few cycles.
            qmp("screendump", filename=str(frame), format="ppm")
            fmt, size, depth, pixels = frame.read_bytes().split(b"\n", 3)
            if (fmt, size, depth, len(pixels)) != (b"P6", b"1272 1696", b"255", 1272 * 1696 * 3):
                raise RuntimeError("Unexpected AO5 scanout")
            frames.append(dict(action=action, state=line.decode().strip(),
                               rgb=hashlib.sha256(pixels).hexdigest()))
            if action == "start":
                start = qmp("query-replay")["icount"]
        count = qmp("query-replay")["icount"] - start
        if count <= 0 or not frames[-1]["state"].startswith("ROOM Home "):
            raise RuntimeError("Incomplete trace")
        uart.sendall(b"q")
        if not console.read().endswith(b"DONE micro\n") or vm.wait(timeout=5):
            raise RuntimeError("Guest did not exit normally")
    return dict(instructions=count, frames=frames)


def measure(folder):
    # All build products and the sample shelf belong to this one run.
    dtb = folder / "synthetic.dtb"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb],
                   input=DTS.encode(), check=True)
    previous = amaro.OUT
    try:
        amaro.OUT = folder
        args = amaro.reading_room(folder, dtb, amaro.DEMO_SHELF, ram_shelf=True)
    finally:
        amaro.OUT = previous
    uart, guest = socket.socketpair()
    with uart, guest:
        uart.settimeout(30)
        fd = guest.fileno()
        args += ["-icount", "shift=0,sleep=on", "-display", "none",
                 "-chardev", f"socket,id=uart,fd={fd}", "-serial", "chardev:uart", "-qmp", "stdio"]
        with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as vm:
            guest.close()
            try:
                return trace(vm, uart, folder / "frame.ppm")
            finally:
                if vm.poll() is None:
                    vm.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, help="verify against JSON from an earlier run")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        current = measure(Path(tmp))
    if not args.compare:
        print(json.dumps(current, indent=2))
        return
    baseline = json.loads(args.compare.read_text())
    for n, (before, after) in enumerate(zip(baseline["frames"], current["frames"], strict=True)):
        if before != after:
            raise SystemExit(f"Frame {n} differs: {before} vs {after}")
    old, new = baseline["instructions"], current["instructions"]
    print(f"{len(ACTIONS)} matching frames and states, {old:,} → {new:,} guest instructions ({new/old-1:+.1%})")


if __name__ == "__main__":
    main()
