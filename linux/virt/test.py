"""Build a diskless ARMhf initramfs and check the GPL ARM32 kernel in QEMU."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "target/gpl-virt"
OUT = WORK / "out"
KERNEL = OUT / "arch/arm/boot/zImage"
RAMDISK = WORK / "root.cpio.gz"
DEB = WORK / "busybox.deb"
DEB_SHA = "2f68dbeaebeda49f3cde34ac421d5add85fb1c837ff7c4a4971945340d9d66ff"
RELEASE = "5.15.41-zero-virt"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def initramfs():
    if digest(DEB) != DEB_SHA:
        raise ValueError("Unexpected BusyBox package checksum")
    payload = subprocess.check_output(["ar", "-p", DEB, "data.tar.xz"])
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:xz") as archive:
        (WORK / "busybox").write_bytes(archive.extractfile("./bin/busybox").read())
    cpio = subprocess.check_output([OUT / "usr/gen_init_cpio", "-t", "0",
                                    "linux/virt/root.list"])
    RAMDISK.write_bytes(gzip.compress(cpio, mtime=0))


def verify(log, expected, failure):
    for symptom in ("Kernel panic", "Oops:", "Internal error:", "BUG:", "Call trace:"):
        if symptom in log:
            raise ValueError(f"kernel fault: {symptom}")
    markers = [f"Linux version {RELEASE} ", f"ZERO kernel={RELEASE} arch=armv7l pid=1",
               "ZERO mounts ready"]
    if failure:
        if "DONE stock" in log or "ZERO reader exited cleanly" in log:
            raise ValueError("invalid page unexpectedly succeeded")
        markers += ["ZERO injecting reader failure", "pages start at 1"]
    else:
        markers += [*expected.splitlines(), "ZERO reader exited cleanly"]
    markers += ["ZERO supervisor alive after child exit", "reboot: Power down"]
    pos = 0
    for marker in markers:
        start = log.find(marker, pos)
        if start < 0:
            raise ValueError(f"missing or out of order: {marker}")
        pos = start + len(marker)
    if not failure and re.findall(r"^PAGE .*", log, re.M) != expected.splitlines()[:8]:
        raise ValueError("unexpected page signature sequence")


def boot(expected, failure):
    path = WORK / ("failure.log" if failure else "boot.log")
    args = "console=ttyAMA0 earlycon=pl011,0x09000000 rdinit=/init panic=1 loglevel=7"
    if failure:
        args += " zero.fail_reader"
    cmd = ["qemu-system-arm", "-machine", "virt,highmem=off", "-cpu", "cortex-a15",
           "-m", "1024M", "-smp", "1", "-accel", "tcg", "-nographic", "-nic", "none",
           "-monitor", "none", "-no-reboot", "-kernel", KERNEL, "-initrd", RAMDISK,
           "-append", args]
    print(f"Booting {KERNEL.name} -> {path.name}", flush=True)
    with path.open("wb") as console:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=console,
                       stderr=subprocess.STDOUT, timeout=60, check=True)
    log = path.read_text(errors="replace")
    verify(log, expected, failure)
    print("PASS reader failure supervised" if failure else "PASS eight ARM32 page signatures")


def main():
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-reader", action="store_true",
                        help="use the previously tested stock/arm32 build")
    args = parser.parse_args()
    if not args.reuse_reader:
        subprocess.run([sys.executable, "stock/arm32/build.py"], check=True)
    expected = subprocess.check_output(["target/stock-arm32/release/inklab-stock"], text=True)
    if not re.fullmatch(r"(PAGE [1-8] [0-9a-f]{16}\n){8}PASS pages=8 size=1272x1696\nDONE stock\n", expected):
        raise ValueError("unexpected native reader output")
    initramfs()
    files = [KERNEL, RAMDISK, OUT / ".config", OUT / "vmlinux", WORK / "captured.config", DEB]
    hashes = {p: digest(p) for p in files}
    for failure in (False, True):
        boot(expected, failure)
    if any(digest(p) != value for p, value in hashes.items()):
        raise ValueError("build changed during test")
    (WORK / "SHA256SUMS").write_text("".join(
        f"{value}  {p.relative_to(WORK)}\n" for p, value in hashes.items()))


if __name__ == "__main__":
    main()
