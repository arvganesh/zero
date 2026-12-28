"""Offline AO5 userspace and QEMU-only GPL ABI fixture. No device access."""
import argparse
import gzip
import os
from pathlib import Path
import re
import subprocess
import time

from demo import CMD, ROOT, WORK, guest
from pm_check import expect, require, shutdown

OUT = WORK / "fixture-out"
IMAGE = WORK / "amaro.cpio.gz"
LOG = WORK / "amaro.log"


def build():
    compiler = ["rustc", "--edition", "2021", "--cfg", "amaro", "-Dwarnings",
                "linux/virt/reader.rs"]
    subprocess.run(compiler + ["--test", "-o", WORK/"amaro-tests"], check=True)
    subprocess.run([WORK/"amaro-tests"], check=True)
    cross = compiler + ["--target", "armv7-unknown-linux-musleabihf", "-C", "linker=rust-lld",
                        "-C", "opt-level=3", "-C", "panic=abort", "-C", "strip=symbols"]
    subprocess.run(cross + ["-o", WORK/"zero-amaro"], check=True)
    subprocess.run(cross + ["--cfg", "fixture", "-o", WORK/"zero-fixture"], check=True)
    root = Path("linux/virt/root.list").read_text().splitlines()
    manifest = ("\n".join(row for row in root if "/bin/reader " not in row) +
                        "\nfile /bin/zero target/gpl-virt/zero-fixture 0755 0 0\n"
                        "file /shelf.bin target/gpl-virt/shelf.bin 0444 0 0\n")
    for name, image in [("zero-fixture", IMAGE), ("zero-amaro", WORK/"amaro-refusal.cpio.gz")]:
        listing = WORK/f"{name}.list"
        listing.write_text(manifest.replace("zero-fixture", name))
        raw = subprocess.check_output([OUT/"usr/gen_init_cpio", "-t", "0", listing])
        image.write_bytes(gzip.compress(raw, compresslevel=3, mtime=0))


def command(flags=""):
    cmd = CMD.copy()
    cmd[cmd.index("-kernel")+1] = OUT/"arch/arm/boot/zImage"
    cmd[cmd.index("-initrd")+1] = IMAGE
    cmd[-1] += " "+flags
    return cmd


def probe():
    log = WORK/"amaro-probe.log"
    cmd = command("zero.probe")
    cmd[cmd.index("-serial")+1] = f"file:{log}"
    subprocess.run(cmd+["-display", "none"], timeout=12, check=True)
    data = log.read_text()
    require("ZERO probe complete" in data and "ZERO epd" not in data and
            "ZERO lights" not in data and "ZERO frame=" not in data, data[-1200:])
    require("ZERO hall path=" in data and "slots=2" in data, "missing AO5 inputs")
    log = WORK/"amaro-refusal.log"
    cmd[cmd.index("-serial")+1] = f"file:{log}"
    cmd[cmd.index("-initrd")+1] = WORK/"amaro-refusal.cpio.gz"
    subprocess.run(cmd+["-display", "none"], timeout=12, check=True)
    data = log.read_text()
    require("unverified AO5 board" in data and "ZERO frame=" not in data, data[-800:])
    print("PASS probe and rejection of virt by physical build", flush=True)


def pages():
    with guest(command(), LOG) as g:
        expect(g, LOG, "ZERO ready")
        g.screen("amaro-home", 0)
        turns = []
        for y, first, last in [(550, 1, 8), (1240, 9, 12), (1500, 13, 16)]:
            turns.append((400, y, first))
            turns.extend((980, 800, n) for n in range(first+1, last+1))
            turns.append((120, 70, 0))
        turns.append((400, 550, 8))
        turns.extend((100 if i%2 == 0 else 900, 700, 7+i%2) for i in range(24))
        seen = {0}
        for count, (x, y, frame) in enumerate(turns, 2):
            g.tap(x, y)
            _, _, hit = g.wait(frame, count)
            if count > 22:
                require(hit == "true", "lost warm page")
            if frame not in seen:
                g.screen(f"amaro-{frame:02}", frame)
                seen.add(frame)
        shutdown(g, LOG)
    data = LOG.read_text()
    markers = re.findall(r"ZERO epd marker=(\d+) full=(true|false) rect=\[(.*?)\]", data)
    require(len(markers)==len(turns)+1 and len(seen)==17, "missing display update")
    require(any(full=="false" and r!="0, 0, 1272, 1696" for _,full,r in markers), "no partial region")
    require("false"*8 not in "".join(m[1] for m in markers), "full refresh overdue")
    print(f"PASS {len(turns)} taps, {len(seen)} exact scanouts, "
          f"{sum(m[1]=='false' for m in markers)} partial updates", flush=True)


def power():
    log = WORK/"amaro-power.log"
    with guest(command("zero.fast"), log) as g:
        expect(g, log, "idle=2 suspend=true eligible=true")
        g.tap(450, 550)
        g.wait(1, 2)
        for i in range(1, 11):
            reason = ["idle", "lid", "key"][(i-1)%3]
            if reason != "idle":
                time.sleep(.6)
                g.key("c" if reason == "lid" else "s")
            expect(g, log, r"ZERO lights off \[0, 0\]", i)
            require(expect(g, log, r"ZERO suspend reason=(\w+)", i)==reason, "wrong sleep reason")
            expect(g, log, r"PM: suspend entry", i)
            time.sleep(.20)
            x = 980 if i % 2 else 100
            if reason == "lid" and i != 5:
                g.tap(x, 800)
                expect(g, log, f"ZERO resumed success={i}\\b")
                require(log.read_text().count("ZERO lights restored")==i-1, "lit closed cover")
                g.key("o")
            elif reason == "lid":
                g.key("o")
            elif reason == "key":
                g.key("s")
            else:
                g.tap(x, 800)
            expect(g, log, f"ZERO resumed success={i}\\b")
            expect(g, log, r"ZERO lights restored \[937, 184\]", i)
            if reason != "idle":
                g.tap(x, 800)
            frame = 1+i%2
            g.wait(frame, 2+i)
            g.screen("amaro-wake", frame)
        shutdown(g, log)
    require(log.read_text().count("ZERO suspend reason")==10, "extra sleep")
    print("PASS 10 sleep cycles, cover filter, key wake, touch wake, light restoration", flush=True)


def faults():
    log = WORK/"amaro-wait.log"
    with guest(command("zero.fail_wait"), log) as g:
        g.tap(450, 550)
        require(g.vm.wait(timeout=8) == 0, "guest failure")
    data = log.read_text()
    require("TimedOut" in data and "ZERO frame=1 " not in data and "ZERO supervisor alive" in data,
            data[-700:])
    for flag in ("charging", "no_wake", "fail_sleep"):
        log = WORK/f"amaro-{flag}.log"
        with guest(command(f"zero.{flag}"), log) as g:
            g.key("s")
            expect(g, log, "ZERO power cancelled" if flag == "fail_sleep" else "ZERO standby reason=key")
            g.tap(450, 550)
            g.wait(1, 2)
            expect(g, log, r"ZERO lights restored \[937, 184\]")
            shutdown(g, log)
        require("PM: suspend entry" not in log.read_text(), f"suspended despite {flag}")
    print("PASS marker timeout, charging, disabled wake and suspend failure rollback", flush=True)


def default_timeout():
    log = WORK/"amaro-default.log"
    with guest(command(), log) as g:
        expect(g, log, "ZERO ready")
        g.tap(450, 550)
        g.wait(1, 2)
        start = time.monotonic()
        expect(g, log, "PM: suspend entry", timeout=140)
        elapsed = time.monotonic()-start
        require(119 <= elapsed <= 135, f"unexpected idle duration {elapsed:.2f}")
        time.sleep(.3)
        g.tap(980, 800)
        g.wait(2, 3)
        expect(g, log, r"ZERO lights restored \[937, 184\]")
        g.screen("amaro-default", 2)
        shutdown(g, log)
    print(f"PASS default sleep after {elapsed:.2f}s and first wake tap", flush=True)


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build",action="store_true",help="rebuild both ARM readers and fixture initrd")
    parser.add_argument("--default", action="store_true", help="also wait two real idle minutes")
    args = parser.parse_args()
    if args.build:
        build()
    probe()
    pages()
    power()
    faults()
    if args.default:
        default_timeout()
