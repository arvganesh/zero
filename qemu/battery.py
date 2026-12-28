"""Read only the host Mac's internal battery for Zero's virtual gauge."""
from contextlib import contextmanager
import mmap
import re
import struct
import subprocess
import sys
import threading

# Low end of the reader's private 2 MiB bank, below the downward stack.
OFFSET = 4 << 20
ADDRESS = 0x40000000 + OFFSET
MAGIC = 0x5A420000
CHARGING = 1 << 8
DISCHARGING = 1 << 9


def decode(report):
    for line in report.splitlines():
        if "InternalBattery-" not in line or re.search(r"present:\s*false", line, re.I):
            continue
        match = re.search(r"\s(\d{1,3})%;\s*([^;]+);", line)
        if match and (percent := int(match[1])) <= 100:
            state = match[2].strip().lower()
            flags = {"charging": CHARGING, "discharging": DISCHARGING}.get(state, 0)
            return MAGIC | flags | percent
    return 0


def sample():
    if sys.platform == "darwin":
        try:
            return decode(subprocess.check_output(
                ["/usr/bin/pmset", "-g", "batt"], text=True, timeout=2,
                stderr=subprocess.DEVNULL))
        except (OSError, subprocess.SubprocessError):
            pass
    return 0


def loader(value=0):
    # Tests and batch launches start with an unavailable gauge. Only an
    # interactive monitor opts into the Mac's charge level and power policy.
    return ["-device", f"loader,addr={ADDRESS:#x},data={value:#x},data-len=4"]


@contextmanager
def monitor(args, folder, *, interval=30):
    """Update the gauge in RAM without sending input or waking the reader."""
    if sys.platform != "darwin":
        yield None
        return
    initial = loader()[1]
    if initial in args:
        args[args.index(initial)] = loader(sample())[1]
    ram = folder / "ram"
    if "memory-backend=memory" not in args:
        # Software-only launches have no companion to set up shared RAM.
        ram = folder / "gauge-ram"
        with ram.open("xb") as stream:
            stream.truncate(1 << 30)
        path = str(ram.absolute()).replace(",", ",,")
        args.extend(["-object", f"memory-backend-file,id=memory,size=1G,mem-path={path},share=on",
                     "-machine", "memory-backend=memory"])
    with ram.open("r+b") as stream, mmap.mmap(stream.fileno(), 4096, offset=OFFSET) as page:
        with refresh(page, interval=interval):
            yield ram


@contextmanager
def refresh(page, *, interval=30, ready=lambda: True):
    """Refresh a single aligned gauge word. Never generate a guest event."""
    done = threading.Event()

    def update():
        while not done.wait(interval):
            if ready():
                page[:4] = struct.pack("<I", sample())

    worker = threading.Thread(target=update, daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()
