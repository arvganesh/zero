"""Summarize already captured PW7 logs offline. No hardware access."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import sys

STAMP = re.compile(r"^\[\s*(\d+\.\d+)\]\s+(.+)")
ONLINE = re.compile(r"charger_hal_charger_update_status: Charger online: ([01]),")
GAUGE = re.compile(r"bd71827-power .*soc_rpt:(\d+) curr:(-?\d+),")


@dataclass
class Interval:
    start: float
    online: bool
    readings: list = field(default_factory=list)

    def summary(self):
        attached = "online" if self.online else "offline"
        prefix = f"{self.start:.2f}s {attached}"
        if not self.readings:
            return f"{prefix}, no gauge samples"
        levels, currents = zip(*self.readings)
        return (f"{prefix}, {len(levels)} samples, {levels[0]}% to {levels[-1]}%, "
                f"{sum(i > 0 for i in currents)} positive current readings, "
                f"raw range {min(currents)} to {max(currents)}")


def intervals(lines):
    current = None
    previous = -1
    for line in lines:
        match = STAMP.match(line)
        if not match:
            continue
        stamp, msg = match.groups()
        now = float(stamp)
        # Do not carry charger state across a reboot or a repeated log.
        if now < previous and current:
            yield current
            current = None
        previous = now
        if change := ONLINE.match(msg):
            online = change[1] == "1"
            if current and online == current.online:
                continue
            if current:
                yield current
            current = Interval(now, online)
        elif current and (gauge := GAUGE.match(msg)):
            percent, raw = map(int, gauge.groups())
            if 0 <= percent <= 100:
                current.readings.append((percent, raw))
    if current:
        yield current


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Supply a saved PW7 dmesg text file")
    with Path(sys.argv[1]).open(errors="replace") as report:
        records = list(intervals(report))
    if not records:
        sys.exit("No PW7 charger transitions recorded")
    for record in records:
        print(record.summary())
