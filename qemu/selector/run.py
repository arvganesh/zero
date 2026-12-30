"""Build and supervise the standalone ARM boot menu."""
import argparse
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent


def build(folder, mode):
    image = folder / (mode + ".elf")
    subprocess.run([
        "rustc", "--edition=2021", "--target", "armv7a-none-eabi",
        "-C", "opt-level=s", "-C", "panic=abort",
        "-C", f"link-arg=-T{HERE.parent / 'entry_probe.ld'}",
        "--cfg", mode, HERE / "menu.rs", "-o", image,
    ], check=True)
    return image


def boot(image, keys=None):
    command = [
        "qemu-system-arm", "-M", "virt", "-cpu", "cortex-a15",
        "-display", "none", "-monitor", "none", "-serial", "stdio",
        "-semihosting-config", "enable=on,target=native", "-kernel", image,
    ]
    output = bytearray()
    deadline = time.monotonic() + 10
    trial = False
    with subprocess.Popen(command, stdin=None if keys is None else subprocess.PIPE,
                          stdout=subprocess.PIPE) as vm:
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([vm.stdout], [], [], remaining)[0]:
                    return False
                chunk = os.read(vm.stdout.fileno(), 4096)
                if not chunk:
                    break
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                output.extend(chunk)
                if keys and b"5s." in output:
                    vm.stdin.write(keys)
                    vm.stdin.flush()
                    keys = b""
                if not trial and b"Starting Zero" in output:
                    trial = True
                    deadline = time.monotonic() + 2
            return vm.wait(timeout=1) == 0 and b" ready (simulation)" in output
        finally:
            if vm.poll() is None:
                # Let QEMU restore terminal settings before forcing shutdown.
                vm.terminate()
                try:
                    vm.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    vm.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fault", choices=["fail", "hang"])
    parser.add_argument("--key", choices=["1", "2", "invalid"],
                        help="send a test key automatically")
    args = parser.parse_args()
    keys = {"1": b"1", "2": b"2", "invalid": b"x", None: None}[args.key]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        mode = "zero_" + args.fault if args.fault else "normal"
        if not boot(build(folder, mode), keys):
            print("Watchdog stopped the guest. Restarting once.", flush=True)
            if not boot(build(folder, "recovery"), b""):
                raise SystemExit("Recovery failed")


if __name__ == "__main__":
    main()
