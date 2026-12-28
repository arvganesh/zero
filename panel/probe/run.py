"""Offline QEMU virt portability checks. Neither timing nor real panel tests."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
TARGETS = (
    ("aarch64-unknown-none", "aarch64", "cortex-a53", 64),
    ("armv7a-none-eabi", "arm", "cortex-a15", 32),
)


# Frame hashes independently cross-checked on the host against a scalar reference.
EXPECTED = [
    "CHECK 1264x1680 pitch=1280 full fnv32=c5e6bec8",
    "CHECK 1264x1680 pitch=1280 partial fnv32=d8c70e40",
    "CHECK 1272x1696 pitch=1280 full fnv32=c64ef895",
    "CHECK 1272x1696 pitch=1280 partial fnv32=62954dd9",
    "CHECK touch 1264x1680 synthetic rotations=4 samples=36",
    "CHECK touch 1272x1696 synthetic rotations=4 samples=36",
]


def run(target, machine, cpu, bits):
    env = dict(os.environ, RUSTFLAGS="-C link-arg=-Tprobe.ld")
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    subprocess.run(
        ["cargo", "build", "--offline", "--locked", "--release",
         "--target", target, "--target-dir", "target"],
        cwd=ROOT, check=True, env=env,
    )
    print(f"QEMU virt {cpu} {target}", flush=True)
    result = subprocess.run(
        [f"qemu-system-{machine}", "-machine", "virt", "-cpu", cpu,
         "-accel", "tcg", "-smp", "1", "-m", "128M", "-nographic",
         "-nic", "none", "-monitor", "none", "-no-reboot",
         "-kernel", f"target/{target}/release/panel-probe"],
        cwd=ROOT, stdout=subprocess.PIPE, text=True, check=True, timeout=15,
    )
    print(result.stdout, end="")
    lines = result.stdout.splitlines()
    if lines != EXPECTED + [f"PASS panel bits={bits}"]:
        raise SystemExit(f"{cpu} failed serial checks")


if __name__ == "__main__":
    for args in TARGETS:
        run(*args)
