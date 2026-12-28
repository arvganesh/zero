"""Cross-check CPU MMIO, model deadlines, reader progress and the stock takeover."""
from . import (idle_card, msdc_trace, native_image as image, panel_watch, stock_return as cold,
               toprgu_trace as trace, wrot_trial as wrot)

SECOND = trace.SECOND
BUDGET = {"off": 0, "missing": 6000, "damaged": 6000, "healthy": 6000, "frozen": 6000, "display": 6000}
EXPIRES = {"frozen", "display"}
BOOTS = EXPIRES | {"healthy"}
HOME = b"ROOM Home page=1 size=1 dark=false marks=0 clips=0 book=1\n"
START = (b"PASS EL0 translation checks\nPASS ARM32 SVC LPAE AO5 FDT GICv3 timer IRQ\n"
         b"PASS AO5 timer=13000000 panel=1272x1696\nPASS RAM shelf records=102\n")
STANDBY = START + HOME + b"RETURN confirm\nRETURN cancelled\n" + HOME + b"POWER standby key\n"


def _cpu(raw):
    """Reconstruct UART and ordered accesses independently of the timer trace."""
    serial, accesses = bytearray(), []
    for line in raw.splitlines():
        m = wrot.ACCESS.fullmatch(line)
        if not m or m[2] != b"0":
            raise RuntimeError("Unexpected reader transaction")
        addr, value, width = int(m[3], 16), int(m[4], 16), int(m[5])
        if addr == 0x11002000 and m[1] == b"write":
            if width != 4 or value > 255 or not line.endswith(b" name 'serial'"):
                raise RuntimeError("Unexpected UART transfer")
            serial.append(value)
        region = line.endswith(b" name 'mt8113.toprgu'")
        if region or addr < image.RGU_BASE + 4096 and addr + width > image.RGU_BASE:
            if (not region or width != 4 or addr not in (image.RGU_BASE, image.RGU_BASE+4, image.RGU_BASE+8)
                    or not serial.startswith(START + HOME)):
                raise RuntimeError("Early or misdirected TOPRGU access")
            accesses.append((m[1], addr - image.RGU_BASE, value))
    return bytes(serial), accesses


def _service(name, raw, records):
    serial, cpu = _cpu(raw)
    if name == "display":
        if serial != START + panel_watch.FAULT:
            raise RuntimeError("Expected failure before first Home")
    elif name == "healthy":
        if not serial.startswith(START + HOME) or not serial.endswith(b"RETURN confirmed\n"):
            raise RuntimeError("Missing explicit confirmation")
    elif serial != STANDBY:
        raise RuntimeError("Unexpected standby reader output")
    result = {}
    due = BUDGET[name] * 10**6
    if name in EXPIRES:
        if not records or records[-1][:2] != (b"expired", 1) or records[-1][3:5] != (0, 0):
            raise RuntimeError("Missing reader expiry")
        expiry, records = records[-1], records[:-1]
        result["expiry_ns"] = expiry[2]
    if cpu != [(op, addr, val) for op, _, _, addr, val, _ in records]:
        raise RuntimeError("Timer trace disagrees with CPU register accesses")
    cycle = [(b"read", 0, 0x2200006d), (b"read", 4, 0xf808), (b"write", 8, 0x1971)]
    expected = ([(b"read", 0, 0), (b"read", 4, 0)] if name == "off" else
                cycle * {"healthy": 4, "frozen": 2}.get(name, 0))
    if cpu != expected:
        raise RuntimeError("Unexpected timer service sequence")
    previous, reloads = 0, []
    for op, epoch, now, _, _, deadline in records:
        if epoch != 1 or now < previous or (due and now >= due):
            raise RuntimeError("Late or misattributed timer access")
        if op == b"write":
            fired = deadline - trace.PERIOD
            if not previous <= fired <= now <= fired + 10**6:
                raise RuntimeError("Wrong reload period")
            reloads.append(fired)
            due = deadline
        if due != deadline:
            raise RuntimeError("Deadline changed without a reload")
        previous = now
    if name in EXPIRES and (expiry[5] != due or not due <= expiry[2] < due + SECOND):
        raise RuntimeError("Incorrect expiry deadline")
    return dict(result, register_reads=len(cpu)-len(reloads), reload_ns=reloads), serial


def validate(name, row, boot, raw, tree):
    trial = dict(row)
    boundary = trace.watch_trace.EXPIRED if name in EXPIRES else trace.guest_trace.RESET
    if (boot is not None) != (name in BOOTS) or len(raw) > trace.warm.TRACE_LIMIT:
        raise RuntimeError("Unexpected boot or oversized trace")
    if boot:
        before, linux = raw.split(boundary)
        # Only the stock boot may have unrelated rejected accesses or card activity.
        if any(token in before for token in (b"Invalid ", b"zero_p8 ")):
            raise RuntimeError("Unexpected reader hardware activity")
        trial["reads"], raw = msdc_trace.validate(raw, return_boot=True)
    if not raw.endswith(trace.warm.STOP):
        raise RuntimeError("Missing final pause")
    head, run = raw[:-len(trace.warm.STOP)].split(trace.warm.START)
    initial, setup = trace._registers(head)
    ms = BUDGET[name]
    if initial != [(b"reset", 1, 0, 0, ms, ms*10**6)]:
        raise RuntimeError("Unexpected inherited timer state")
    if boot:
        run, linux = run.split(boundary)
    records, zero = trace._registers(run)
    service, serial = _service(name, zero, records)
    trial.update(service)
    if name == "display":
        setup, trial["reader_io"] = panel_watch._startup_io(setup, zero)
    else:
        trial["reader_io"] = idle_card.validate(setup + zero)
        trial["reader_io"]["touch_transfers"] = cold._check_dma(zero, row["frames"], expected=row["frames"])
    if boot:
        marker, tail = linux.split(b"zero_rgu reset ", 1)
        first, rest = tail.split(b"\n", 1)
        reset, _ = trace._registers(b"zero_rgu reset " + first + b"\n")
        if len(reset) != 1 or reset[0][:2] != (b"reset", 2) or reset[0][3:] != (0, 0, 0):
            raise RuntimeError("Unexpected timer state after reset")
        info, data, slot = boot
        if not data.startswith(serial):
            raise RuntimeError("Console differs from CPU UART writes")
        observed = dict(info, reset_ns=reset[0][2])
        mode = "confirmed" if name == "healthy" else "expired"
        if name == "display":
            panel_watch._serial(START, data[:info["early_bytes"]], startup=True)
            data = data[len(serial):]
            observed["early_bytes"] -= len(serial)
            mode = "control"
        trace._one(setup, marker + rest, observed, data, slot, tree, mode, 2, None, extended=name == "display")
        trial["stock"] = observed
    return trial
