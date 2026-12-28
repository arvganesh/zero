"""Launch the graphical reader, or verify its real QEMU framebuffer headlessly."""
import argparse
from contextlib import contextmanager
from types import SimpleNamespace
import gzip
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

from test import ROOT, WORK, OUT, KERNEL, RELEASE, digest

IMAGE = WORK / "demo.cpio.gz"
LOG = WORK / "demo.log"
CMD = ["qemu-system-arm", "-machine", "virt,highmem=off", "-cpu", "cortex-a15",
       "-accel", "tcg", "-smp", "1", "-m", "1024M", "-nic", "none", "-no-reboot",
       "-global", "virtio-mmio.force-legacy=false", "-device", "virtio-gpu-device,xres=1272,yres=1696", "-device", "virtio-keyboard-device",
       "-device", "virtio-tablet-device", "-monitor", "none", "-serial", f"file:{LOG}",
       "-kernel", KERNEL, "-initrd", IMAGE, "-append",
       "console=ttyAMA0 rdinit=/init panic=1 loglevel=7 video=Virtual-1:1272x1696-32 vt.global_cursor_default=0"]


def build():
    subprocess.run([sys.executable, "linux/virt/typeset.py"], check=True)
    subprocess.run(["rustc", "--edition", "2021", "--target", "armv7-unknown-linux-musleabihf",
                    "-C", "linker=rust-lld", "-C", "opt-level=3", "-C", "panic=abort",
                    "-C", "strip=symbols", "linux/virt/reader.rs", "-o", WORK/"zero"], check=True)
    lines = Path("linux/virt/root.list").read_text().splitlines()
    manifest = WORK/"demo.list"
    manifest.write_text("\n".join(line for line in lines if "/bin/reader " not in line) +
                        "\nfile /bin/zero target/gpl-virt/zero 0755 0 0\n"
                        "file /shelf.bin target/gpl-virt/shelf.bin 0444 0 0\n")
    raw = subprocess.check_output([OUT/"usr/gen_init_cpio", "-t", "0", manifest])
    IMAGE.write_bytes(gzip.compress(raw, compresslevel=3, mtime=0))


@contextmanager
def guest(cmd=CMD, log_path=LOG):
    from PIL import Image
    cmd = cmd.copy()
    cmd[cmd.index("-serial")+1] = f"file:{log_path}"
    log_path.write_text("")
    begin = time.monotonic()
    vm = subprocess.Popen(cmd+["-display", "none", "-qmp", "stdio"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True)

    def qmp(command, **args):
        vm.stdin.write(json.dumps({"execute": command, "arguments": args})+"\n")
        vm.stdin.flush()
        while True:
            msg = json.loads(vm.stdout.readline())
            if "error" in msg:
                raise RuntimeError(msg)
            if "return" in msg:
                return msg["return"]

    def key(k):
        qmp("send-key", keys=[{"type": "qcode", "data": k}], **{"hold-time": 12})

    def tap(x, y):
        qmp("input-send-event", events=[
            {"type": "abs", "data": {"axis": "x", "value": int(x*32767/1272)}},
            {"type": "abs", "data": {"axis": "y", "value": int(y*32767/1696)}},
            {"type": "btn", "data": {"button": "left", "down": True}},
        ])
        qmp("input-send-event", events=[{"type": "btn", "data": {"button": "left", "down": False}}])

    def wait(frame, count):
        stop = time.monotonic()+20
        while time.monotonic() < stop:
            log = log_path.read_text(errors="replace")
            rows = re.findall(r"ZERO frame=(\d+) submit_us=(\d+) hit=(true|false)\n", log)
            if len(rows) >= count:
                if len(rows) != count or int(rows[-1][0]) != frame:
                    raise RuntimeError(rows)
                return rows[-1]
            if vm.poll() is not None:
                break
            time.sleep(.003)
        raise RuntimeError(log_path.read_text(errors="replace")[-900:])

    def screen(name, frame):
        path = log_path.with_suffix(".ppm")
        stop = time.monotonic()+4
        with (WORK/"shelf.gray").open("rb") as src:
            src.seek(3+frame*1272*1696)
            expected = src.read(1272*1696)
        while time.monotonic() < stop:
            qmp("screendump", filename=str(path))
            with Image.open(path) as output:
                if output.size == (1272, 1696) and all(c.tobytes() == expected for c in output.split()):
                    output.save(WORK/f"{name}.png")
                    return
            time.sleep(.02)
        raise RuntimeError(f"incorrect scanout for {name}")

    try:
        qmp("qmp_capabilities")
        wait(0, 1)
        yield SimpleNamespace(vm=vm, qmp=qmp, key=key, tap=tap, wait=wait, screen=screen,
                              ready=time.monotonic()-begin, begin=begin)
    finally:
        if vm.poll() is None:
            vm.terminate()
            vm.wait(timeout=5)


def check():
    with guest() as g:
        vm, key, tap, wait, screen = g.vm, g.key, g.tap, g.wait, g.screen
        ready = g.ready
        print(f"Home submitted in {ready:.3f}s", flush=True)
        screen("home-guest", 0)
        home_verified = time.monotonic()-g.begin
        timings = []
        misses = []
        verified = {0}
        # Exercise absolute pointer actions, each page of all three books,
        # and resume on page eight. Then alternate the last two pages.
        actions = [((510, 595), 1), ((980, 990), 2), ((110, 540), 1), ((132, 74), 0)]
        for command, start, end in [((320, 1240), 9, 12), ("3", 13, 16), ("1", 1, 8)]:
            actions.append((command, start))
            actions.extend(("right", n) for n in range(start+1, end+1))
            actions.append(("esc", 0))
        actions.append(("1", 8))
        for i, (k, frame) in enumerate(actions, 2):
            if isinstance(k, tuple):
                tap(*k)
            else:
                key(k)
            _, micros, hit = wait(frame, i)
            if hit == "false":
                misses.append(int(micros)/1000)
            if frame not in verified or i == len(actions)+1:
                name = {1: "page-guest", 2: "next-guest"}.get(frame, f"page-{frame:02}-guest")
                screen(name, frame)
                verified.add(frame)
        for i in range(20):
            key("left" if i % 2 == 0 else "right")
            _, micros, hit = wait(7+i % 2, len(actions)+2+i)
            if hit != "true":
                raise RuntimeError("unexpected page eviction")
            timings.append(int(micros)/1000)
        key("q")
        vm.wait(timeout=10)
        log = LOG.read_text()
        if vm.returncode or not all(m in log for m in (
                f"ZERO kernel={RELEASE} arch=armv7l pid=1", "ZERO supervisor alive", "reboot: Power down")):
            raise RuntimeError("guest did not complete normally")
        print(f"PASS {len(actions)+20} transitions, {len(verified)} distinct exact scanouts")
        stats = {"host_start_to_home_submit_s": ready, "home_verified_s": home_verified,
                 "warm_submit_ms": timings, "uncached_submit_ms": misses,
                 "median_ms": statistics.median(timings), "p95_ms": sorted(timings)[18],
                 "uncached_median_ms": statistics.median(misses),
                 "kernel_sha256": digest(KERNEL), "initrd_sha256": digest(IMAGE)}
        print(stats)
        (WORK/"timing.json").write_text(json.dumps(stats, indent=2)+"\n")


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--idle-seconds", type=int, help="automatic suspend delay, 0 disables sleep")
    args = parser.parse_args()
    if args.idle_seconds is not None:
        if not 0 <= args.idle_seconds <= 86400:
            parser.error("--idle-seconds must be between 0 and 86400")
        CMD[-1] += f" zero.idle={args.idle_seconds}"
    if args.build:
        build()
    if args.check:
        check()
    else:
        subprocess.run(CMD, check=True)
