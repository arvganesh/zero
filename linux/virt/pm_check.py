"""QEMU suspend regression and ARM virtual timer comparison."""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import time

from demo import CMD, IMAGE, KERNEL, OUT, ROOT, WORK, digest, guest


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def expect(g, log, pattern, count=1, timeout=6):
    limit = time.monotonic() + timeout
    while time.monotonic() < limit:
        text = log.read_text(errors="replace")
        matches = re.findall(pattern, text)
        if len(matches) >= count:
            return matches[count-1]
        if g.vm.poll() is not None:
            break
        time.sleep(.01)
    raise RuntimeError(f"missing {pattern} #{count}\n{text[-1400:]}")


def shutdown(g, log):
    g.key("q")
    require(g.vm.wait(timeout=8) == 0, "guest exit error")
    data = log.read_text()
    require("ZERO supervisor alive" in data and "reboot: Power down" in data, "unclean exit")
    require(not re.search(r"Kernel panic|Oops:|BUG:|WARNING:|ZERO pm idle-only", data),
            "guest fault or power policy disabled")


def irq_window(g, duration):
    g.qmp("trace-event-set-state", name="gic_acknowledge_irq", enable=True)
    time.sleep(duration)
    g.qmp("trace-event-set-state", name="gic_acknowledge_irq", enable=False)


def benchmark(tag, kernel, image):
    trace = WORK/f"{tag}-irq.log"
    log = WORK/f"{tag}-active.log"
    cmd = CMD.copy()
    cmd[cmd.index("-kernel")+1] = kernel
    cmd[cmd.index("-initrd")+1] = image
    trace.write_text("")
    times = {"cached": [], "uncached": [], "input_to_log": []}
    with guest(cmd+["-D", str(trace)], log) as g:
        expect(g, log, "ZERO ready")
        g.key("ret")
        g.wait(1, 2)
        time.sleep(.5)
        irq_window(g, 5)
        # Turn through the book in both directions, then repeat cached turns.
        pages = list(range(2, 9)) + list(range(7, 0, -1))
        turns = pages * 2 + [2, 1] * 30
        prev = 1
        for i, page in enumerate(turns, 3):
            time.sleep(.035)
            start = time.monotonic()
            g.key("right" if page > prev else "left")
            _, micros, hit = g.wait(page, i)
            times["input_to_log"].append((time.monotonic()-start)*1000)
            times["cached" if hit == "true" else "uncached"].append(int(micros)/1000)
            prev = page
        require("PM: suspend entry" not in log.read_text(), "sleep during active use")
        shutdown(g, log)
    # On QEMU virt with GICv2, INTID 27 is the ARM virtual timer PPI.
    timer = trace.read_text().count("acknowledged irq 27\n")
    medians = {key: statistics.median(v) for key, v in times.items()}
    print(tag, "timer IRQs in 5s", timer, "median ms", medians, flush=True)
    return dict(timer_irqs=timer, median_ms=medians, samples_ms=times,
                kernel=digest(kernel), image=digest(image))


def cycles(default=False):
    cmd = CMD.copy()
    log = WORK/("default-pm.log" if default else "sleep.log")
    trace = WORK/(log.stem+"-irq.log")
    if not default:
        cmd[-1] += " zero.idle=2"
    trace.write_text("")
    with guest(cmd+["-D", str(trace)], log) as g:
        delay = 120 if default else 2
        expect(g, log, f"ZERO pm armed idle_s={delay} wake_inputs=2")
        g.key("ret")
        g.wait(1, 2)
        frame, count = 1, 2
        if not default:
            # Extend the deadline beyond the original idle timeout.
            for frame in (2, 1, 2, 1):
                time.sleep(.7)
                g.key("right" if frame == 2 else "left")
                count += 1
                g.wait(frame, count)
            require("PM: suspend entry" not in log.read_text(), "input failed to reset idle")
        started = time.monotonic()
        latency = []
        sources = {}
        for turn in range(1 if default else 10):
            manual = turn >= 2
            if manual:
                time.sleep(.6)
                g.key("s")
            expect(g, log, "ZERO pm sleep reason="+("key" if manual else "idle"),
                   turn-1 if manual else turn+1, timeout=delay+5)
            if turn == 0:
                elapsed = time.monotonic()-started
                require(delay-.25 <= elapsed <= delay+4, f"unexpected deadline {elapsed}")
            expect(g, log, r"PM: suspend entry \(s2idle\)", turn+1)
            if not default:
                time.sleep(.25)
            if turn == 0:
                time.sleep(.4)
                irq_window(g, 5)
                g.screen("sleep-retained", frame)
            else:
                time.sleep(.15)
            require(log.read_text().count("PM: suspend exit") == turn, "spurious wake")
            source = "pointer" if turn % 2 else "keyboard"
            before = time.monotonic()
            if source == "pointer":
                g.tap(135, 640)
            else:
                g.key("right")
            frame = 1 if frame == 2 else 2
            count += 1
            g.wait(frame, count)
            latency.append((time.monotonic()-before)*1000)
            irq = expect(g, log, rf"ZERO pm resumed irq=(\d+) success={turn+1} fail=0")
            require(sources.setdefault(source, irq) == irq, "wake IRQ changed")
            g.screen("wake-"+source, frame)
            print(f"PASS cycle {turn+1}: {source} IRQ {irq}, frame {frame}", flush=True)
        if not default:
            require(len(set(sources.values())) == 2, "expected distinct wake IRQs")
        shutdown(g, log)
    timer = trace.read_text().count("acknowledged irq 27\n")
    require(timer == 0, f"{timer} timer interrupts during suspend")
    return dict(idle_s=elapsed, wake_to_log_ms=latency, irqs=sources, timer_irqs=timer,
                kernel=digest(KERNEL), image=digest(IMAGE))


def special_guest(name, setup):
    # Build a separate fixture. Never add a periodic wake timer to the reader.
    script = WORK/f"{name}.sh"
    script.write_text(Path("linux/virt/check-reader").read_text().replace(
        "exec /bin/zero", setup+"\n    exec /bin/zero"))
    manifest = WORK/f"{name}.list"
    manifest.write_text((WORK/"demo.list").read_text().replace(
        "linux/virt/check-reader", str(script.relative_to(ROOT))))
    archive = WORK/f"{name}.cpio.gz"
    data = subprocess.check_output([OUT/"usr/gen_init_cpio", "-t", "0", manifest])
    archive.write_bytes(gzip.compress(data, compresslevel=3, mtime=0))
    cmd = CMD.copy()
    cmd[cmd.index("-initrd")+1] = archive
    cmd[-1] += " zero.idle=2"
    return cmd


def edge_cases():
    log = WORK/"missing-wake.log"
    cmd = special_guest("missing-wake",
                        "echo disabled > /sys/class/input/event0/device/device/power/wakeup")
    with guest(cmd, log) as g:
        expect(g, log, "ZERO pm idle-only: input wake disabled")
        time.sleep(2.5)
        g.key("s")
        time.sleep(.3)
        g.key("ret")
        g.wait(1, 2)
        require("suspend entry" not in log.read_text(), "slept without a wake path")
        g.key("q")
        require(g.vm.wait(timeout=6) == 0 and "Power down" in log.read_text(), "exit failed")
    print("PASS disabled wake path stays usable", flush=True)

    log = WORK/"alarm.log"
    cmd = special_guest("alarm", "echo +6 > /sys/class/rtc/rtc0/wakealarm")
    with guest(cmd, log) as g:
        expect(g, log, r"PM: suspend entry \(s2idle\)")
        expect(g, log, "ZERO pm resumed irq=[0-9]+ success=1 fail=0", timeout=10)
        require(re.search(r"Resume caused by IRQ [0-9]+, rtc-pl031", log.read_text()), "wrong alarm source")
        g.screen("alarm-retained", 0)
        g.key("ret")
        g.wait(1, 2)
        shutdown(g, log)
    print("PASS RTC wake retained Home and accepted the next key", flush=True)

    log = WORK/"manual-wake.log"
    with guest(CMD, log) as g:
        expect(g, log, "ZERO pm armed")
        g.key("s")
        expect(g, log, r"PM: suspend entry \(s2idle\)")
        time.sleep(.5)
        g.key("s")
        expect(g, log, "ZERO pm resumed irq=[0-9]+ success=1 fail=0")
        time.sleep(.8)
        require(log.read_text().count("PM: suspend entry") == 1, "sleep key caused immediate re-entry")
        g.screen("manual-retained", 0)
        # A second navigation request in the wakeup_count guard interval
        # should cancel a pending manual suspend.
        g.key("s")
        time.sleep(.035)
        g.key("ret")
        g.wait(1, 2)
        time.sleep(.4)
        require(log.read_text().count("PM: suspend entry") == 1, "slept over fresh input")
        shutdown(g, log)
    print("PASS sleep key wake, no immediate resleep, input cancels pending sleep")


if __name__ == "__main__":
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--default", action="store_true", help="exercise the production delay")
    group.add_argument("--compare", action="store_true", help="compare against before-pm images")
    group.add_argument("--edges", action="store_true", help="RTC, wake loss and input races")
    parser.add_argument("--pairs", type=int, default=1, help="alternate order across comparison runs")
    args = parser.parse_args()
    if args.pairs < 1 or (args.pairs != 1 and not args.compare):
        parser.error("--pairs needs --compare and a positive count")
    if args.edges:
        edge_cases()
        raise SystemExit(0)
    if args.compare:
        old = WORK/"before-pm"
        variants = {"before": (old/"zImage", old/"demo.cpio.gz"), "after": (KERNEL, IMAGE)}
        results = {tag: {"runs": []} for tag in variants}
        for index in range(args.pairs):
            for tag in (reversed(variants) if index % 2 else variants):
                run = benchmark(f"{tag}-{index+1}", *variants[tag])
                results[tag]["runs"].append(run)
        for tag, summary in results.items():
            runs = summary["runs"]
            summary["timer_irqs"] = statistics.median(r["timer_irqs"] for r in runs)
            summary["median_ms"] = {
                key: statistics.median(t for r in runs for t in r["samples_ms"][key])
                for key in runs[0]["samples_ms"]}
            print(tag, summary["timer_irqs"], summary["median_ms"])
        require(results["after"]["timer_irqs"] < results["before"]["timer_irqs"],
                "expected fewer idle timer IRQs and an active trace")
        name = "power-comparison"
    else:
        results = cycles(args.default)
        name = "power-default" if args.default else "power-cycles"
    (WORK/f"{name}.json").write_text(json.dumps(results, indent=2)+"\n")
