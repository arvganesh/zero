"""Summarize local PW7 passive logs. Omit uptime and device-specific metadata."""
import csv
from pathlib import Path
import re
from statistics import median
import sys


def samples(path):
    report = path.read_text()
    if not re.match(r"Zero PW7 (?:passive|quick) v1\n", report):
        raise ValueError("Expected a Zero PW7 passive report")
    start = None
    rows = []
    sections = report.split("\ntick ")[1:]
    for index, section in enumerate(sections):
        lines = section.splitlines()
        now = float(lines[0])
        if start is None:
            start = now
        data = {fields[0]: fields[1:] for line in lines[1:] if (fields := line.split())}
        try:
            available = int(data["MemAvailable:"][0])
            current = int(data["bd71827_bat/current_now"][0])
            voltage = int(data["bd71827_bat/voltage_now"][0])
            irq = [sum(map(int, data[k][:2])) for k in ("171:", "172:")]
        except (KeyError, IndexError, ValueError):
            if index + 1 == len(sections) and not report.endswith("END Zero\n"):
                break
            raise ValueError("Incomplete PW7 sample") from None
        if rows and (now - start <= rows[-1][0] or any(x < y for x, y in zip(irq, rows[-1][-2:]))):
            raise ValueError("Non-monotonic telemetry")
        rows.append((round(now - start, 2), available, current, voltage,
                     round(-current * voltage / 1e9, 3), *irq))
    if len(rows) < 2:
        raise ValueError("Too few samples")
    return rows, report.endswith("END Zero\n")


def write(paths, output):
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["run", "seconds", "available_KiB", "current_uA", "voltage_uV",
                     "draw_mW", "irq171_delta", "irq172_delta"])
    for n, path in enumerate(paths, 1):
        rows, complete = samples(path)
        for row in rows:
            writer.writerow([n, *row[:-2], row[-2] - rows[0][-2], row[-1] - rows[0][-1]])
        ram = [r[1] / 1024 for r in rows]
        watts = [r[4] / 1000 for r in rows]
        print(f"Run {n} ({'complete' if complete else 'partial'}), {len(rows)} samples, "
              f"{rows[-1][0]} s between first and last. Available {min(ram):.1f}–{max(ram):.1f} MiB, "
              f"median {median(watts):.3f} W, range {min(watts):.3f}–{max(watts):.3f} W, "
              f"IRQ deltas {rows[-1][-2]-rows[0][-2]} and {rows[-1][-1]-rows[0][-1]}.",
              file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Pass the passive report paths in recording order.")
    write([Path(p) for p in sys.argv[1:]], sys.stdout)
