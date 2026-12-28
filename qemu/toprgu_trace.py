"""Validate Linux takeover of a simulated countdown, including post-mount I/O."""
import re
import struct

from . import (guest_return as guest, guest_trace, idle_card, ram_map, stock_geometry as stock,
               stock_return as cold, warm_trace as warm, watch_trace, watchdog_map as wdt)

SECOND = 10**9
PERIOD = 31 * SECOND
BUDGET = {"control": 0, "expired": 6000, "confirmed": 31000}
RESUME = b"runstate_set current_run_state 4 (paused) new_state 9 (running)\n"
LIMIT = 1 << 20
PARTS = {i: part for i, part in enumerate(stock.user_area.PARTS, 1)}
FAIL = re.compile(rb"Kernel panic|\bOops:|BUG: unable to handle|Unable to handle kernel|Internal error:|"
                  rb"kinit: /sbin/init:|EXT4-fs error \(device dm-0\)|error while loading shared libraries:|reboot: Restarting system|watchdog[0-9]+: watchdog did not stop", re.I)


def _coverage(spans):
    end = used = 0
    for start, stop in sorted(spans):
        used += max(0, stop - max(end, start))
        end = max(end, stop)
    return used


def _requests(raw, card):
    # Count unique byte coverage independently of repeated metadata writes.
    # In this reviewed model CMD38 issues ZERO_WRITE | MAY_UNMAP (0x6).
    requests = {}
    for line in raw.splitlines():
        m = stock.IO.fullmatch(line)
        if m is None or (m[2], m[3]) != card:
            raise RuntimeError("Invalid late block request or changed virtual card")
        start, count = int(m[4]), int(m[5])
        stop = start + count
        flags = line.split()[-1]
        if (start % 512 or count % 512 or not count or stop > stock.SIZE
                or flags not in (b"0x0", b"0x6")):
            raise RuntimeError("Unexpected late block extent or flags")
        if m[1] == b"preadv":
            if flags != b"0x0":
                raise RuntimeError("Unexpected read flags")
            continue
        part = next((i for i, p in PARTS.items() if p.start <= start and stop <= p.end), None)
        if part not in (5, 7, 9, 10) or (part == 7 and flags != b"0x6"):
            raise RuntimeError("Unexpected stock modification outside the observed partitions")
        kinds = requests.setdefault(str(part), {"write": [], "discard": []})
        kinds["discard" if flags == b"0x6" else "write"].append((start, stop))
    result = {}
    for index, kinds in requests.items():
        result[index] = {op: dict(requests=len(spans), total_bytes=sum(b-a for a, b in spans),
                                  unique_bytes=_coverage(spans)) for op, spans in kinds.items()}
    return result


def _uart(data, boundary, name, repeat, *, extended=False):
    if not 0 < boundary < len(data) <= LIMIT or FAIL.search(data):
        raise RuntimeError("Missing late evidence or guest fault")
    early, late = data[:boundary], data[boundary:]
    if name == "confirmed":
        serial = guest._serial(early, boot_mib=4)
    else:
        if name == "expired":
            prefix, sep, early = early.partition(b"POWER standby key\n")
            if (not sep or prefix.count(b"PASS ARM32 SVC") != 1 or prefix.count(b"ROOM Home") != 2
                    or prefix.count(b"RETURN confirm\n") != 1 or prefix.count(b"RETURN cancelled\n") != 1
                    or b"U-Boot" in prefix):
                raise RuntimeError("Expected a live reader in standby before expiry")
        if any(token in early for token in (b"PASS ARM32", b"ROOM ", b"RETURN ", b"POWER ")):
            raise RuntimeError("Unexpected Zero restart")
        serial = stock._serial(early, True, boot_mib=4)
    if (data.count(stock.MOUNT) != 1 or data.count(b"Linux version ") != 1
            or data.count(b"U-Boot 2019.04-") != 1 or late.count(stock.LOOP) != 1
            or any(word in late for word in (b"PASS ARM32", b"ROOM ", b"RETURN ", b"Starting kernel ..."))
            or any(stock.STOCK_DEVICE.search(line) and stock.STORAGE_FAILURE.search(line)
                   for line in late.splitlines())):
        raise RuntimeError("Late stock storage failure or duplicate boot")
    # Device registration queues a worker. The second ping and the
    # registration message can appear in either order.
    kicks, order, previous = [], [], -1
    for line in data.decode("utf-8", "replace").splitlines():
        if not wdt._RELATED.search(line):
            continue
        match = wdt._ROW.fullmatch(line)
        if not match:
            raise RuntimeError("Malformed watchdog console output")
        stamp = int(match[1])*10**6 + int(match[2])
        if stamp < previous:
            raise RuntimeError("Non-monotonic Linux clock")
        previous = stamp
        order.append(match[3])
        if match[3] == wdt._KICK:
            kicks.append(stamp)
    k, s, e = wdt._KICK, wdt._START, wdt._ENABLED
    periodic = [k] * (4 if extended else 2)
    if (order not in ([k, s, k, e] + periodic, [k, s, e, k] + periodic)
            or not 0 < kicks[1] - kicks[0] < 10**6 or late.count(k.encode()) != len(periodic)):
        raise RuntimeError("Incomplete watchdog service across mount")
    workers = [b-a for a, b in zip(kicks[1:], kicks[2:])]
    if any(not 14_000_000 < v < 17_000_000 for v in workers):
        raise RuntimeError("Unexpected periodic Linux service")
    created = b"varlocal mkfs succeeded" in late
    if (created == repeat or b"varlocal mount succeeded" not in late or
            any((b"EXT4-fs (mmcblk0p%d): mounted filesystem" % i) not in late for i in (5, 9))):
        raise RuntimeError("Unexpected late persistent-volume behavior")
    updated = late.count(b"flagfuncs:Version Hash updated - Previous: NOT_SET,")
    created_p5 = late.count(b"filesystems_pdata:createpdata:Creating /pdata filesystem")
    existing_p5 = late.count(b"filesystems_pdata:mountpdata:success mounting persistent partition")
    if (updated > 1 or created_p5 + existing_p5 != 1
            or late.count(b"flagfuncs:Version Hash updated") != updated):
        raise RuntimeError("Unexpected persistent volume or version comparison")
    areas = serial.pop("linux_boot_areas")
    return serial, dict(boot_areas=areas, worker_us=workers, varlocal_created=created,
                        sys99=b":sys99:sys99" in late, version_created=bool(updated),
                        pdata_created=bool(created_p5))


def _dtb(slot, tree):
    # Stock and the test reader reuse this location. Compare only the
    # static hardware binding across boots. No /chosen, serial or raw slots.
    if len(slot) != ram_map.DTB_LIMIT - ram_map.DTB:
        raise RuntimeError("Invalid stock DTB slot")
    magic, size = struct.unpack_from(">II", slot)
    if magic != 0xd00dfeed or not 40 <= size <= len(slot) or slot[:size] == tree:
        raise RuntimeError("Stock tree not found or identical to the supplied tree")
    nodes = ram_map._nodes(slot[:size], max_tokens=50000)
    if any(nodes[wdt.WDT].get(k) != v for k, v in wdt._EXPECTED.items()):
        raise RuntimeError("Stock launch lost the watchdog binding")
    captured = ram_map._nodes(tree, max_tokens=50000)
    storage = "/mmc@11230000"
    if (nodes.keys() != captured.keys() or captured[storage]["compatible"] != b"falcon_blk\0"
            or nodes[storage]["compatible"] != b"mediatek,mt8518-mmc\0mediatek,mt8516-mmc\0"):
        raise RuntimeError("Unexpected captured or simulated storage binding")
    # Compare only statuses. No device-specific properties leave the parser.
    changed = {path: (captured[path].get("status"), props.get("status"))
               for path, props in nodes.items() if captured[path].get("status") != props.get("status")}
    on, off = b"okay\0", b"disabled\0"
    expected = {"/i2c@11007000/lis2du12@19": (off, on),
                "/i2c@11007000/opt3001@44": (off, None),
                "/i2c@11007000/temperature-sensor@70": (off, on),
                "/vs0": (on, off), "/vs1": (on, off), "/vs2": (off, on), "/vs3": (off, on)}
    if changed != expected or any(captured[wdt.WDT].get(k) != v for k, v in wdt._EXPECTED.items()):
        raise RuntimeError("Unexpected stock or captured board profile")
    return dict(bytes=size, watchdog_route_matches=True, different_from_reader_tree=True,
                status_changes=len(changed), storage_binding="mediatek,mt8518-mmc")


def _registers(chunk):
    records, rows = [], []
    for row in chunk.splitlines(keepends=True):
        if not row.startswith(b"zero_rgu"):
            rows.append(row)
            continue
        match = re.fullmatch(rb"zero_rgu (reset|expired|write|read) ([12]) (\d{1,19}) ([0-9a-f]{1,3}) "
                             rb"([0-9a-f]{1,8}) (\d{1,19})\n", row)
        if not match:
            raise RuntimeError("Invalid or rejected TOPRGU access")
        op, index, stamp, offset, value, due = match.groups()
        records.append((op, int(index), int(stamp), int(offset, 16), int(value, 16), int(due)))
    return records, b"".join(rows)


def _profile(records, epoch, obs, late, *, extended=False):
    # A first reload before the enable write cannot arm a stopped timer.
    # Stock U-Boot makes three disabled MODE writes before the CPU entry.
    off = 0x22000000
    w, r = b"write", b"read"
    expected = ([(w, 8, 0x1971)] * (4 if extended else 2) if late else
                [(r, 0, 0), (w, 0, off), (r, 0, off), (w, 0, off),
                 (r, 0, off), (w, 0, off), (r, 36, 0),
                 (r, 0, off), (w, 4, 0xf808), (w, 8, 0x1971), (r, 0, off),
                 (w, 0, off | 0x6d), (r, 36, 0), (w, 36, 0x60000000), (w, 8, 0x1971)])
    if [(op, addr, value) for op, _, _, addr, value, _ in records] != expected:
        raise RuntimeError("Unexpected virtual TOPRGU register sequence")
    stamp = obs["mounted"]["now"] if late else obs["reset_ns"]
    due = obs["mounted"]["due"] if late else 0
    for op, index, now, addr, value, deadline in records:
        if index != epoch or now < stamp or (due and now >= due):
            raise RuntimeError("Late or misattributed TOPRGU access")
        if op == w and ((addr == 0 and value & 1) or (addr == 8 and due)):
            # The timer is scheduled before QEMU timestamps the log line.
            # Bound that small recording delay without shifting the deadline.
            armed = deadline - PERIOD
            if not stamp <= armed <= now <= armed + 1_000_000:
                raise RuntimeError("Incorrect new TOPRGU period")
            due = deadline
        if deadline != due:
            raise RuntimeError("Inconsistent virtual TOPRGU deadline")
        stamp = now
    sample = obs["final" if late else "mounted"]
    if not stamp <= sample["now"] < due or sample["due"] != due:
        raise RuntimeError("Paused timer state disagrees with the trace")


# First filesystem blocks of /usr/lib/libenvload.so.1.0, libnih.so.1.0.0 and libdbus-1.so.3.4.0
# in the exact archived p8 checked by stock_geometry._copy (debugfs bmap).
LIBRARIES = {"libenvload": 16788, "libnih": 266558, "libdbus": 121074}


def _library_reads(raw):
    seen = dict.fromkeys(LIBRARIES, False)
    for m in stock.IO.finditer(raw):
        if m[1] != b"preadv":
            continue
        start, length = int(m[4]), int(m[5])
        for name, block in LIBRARIES.items():
            offset = stock.P8.start + block * 4096
            if start <= offset and offset + 4096 <= start + length:
                seen[name] = True
    return seen


def _one(setup, raw, obs, data, slot, tree, name, epoch, previous_card, *, boundary=warm.STOP + RESUME, extended=False):
    early, later = raw.split(boundary)
    front, clean = _registers(early)
    late, after = _registers(later)
    _profile(front, epoch, obs, False)
    _profile(late, epoch, obs, True, extended=extended)
    entry = stock.ENTRY.search(early)
    if not entry or early[:entry.start()].count(b"zero_rgu ") != 7:
        raise RuntimeError("TOPRGU writes attributed to the wrong startup stage")
    stock_log = guest_trace._stock(clean)
    early_io = stock._io(setup + stock_log, True)
    cards = {(m[2], m[3]) for m in stock.IO.finditer(stock_log)}
    if len(cards) != 1 or (previous_card is not None and previous_card not in cards):
        raise RuntimeError("Inconsistent virtual card handles")
    card = cards.pop()
    late_records = guest_trace._stock(after)
    late_io = _requests(late_records, card)
    obs["library_blocks_read"] = _library_reads(stock_log[stock.ENTRY.search(stock_log).end():] + late_records)
    if not all(obs["library_blocks_read"].values()):
        raise RuntimeError("Missing stock shared-library block reads")
    serial, log = _uart(data, obs.pop("early_bytes"), name, previous_card is not None, extended=extended)
    obs.update(log, hardware_tree=_dtb(slot, tree), early=dict(**serial, **early_io), late=late_io,
               enabled_ns=front[11][5] - PERIOD, reload_ns=[r[5] - PERIOD for r in [front[-1], *late]])
    return card


def validate(name, state, boots, raw, tree):
    if len(raw) > warm.TRACE_LIMIT or not raw.endswith(warm.STOP):
        raise RuntimeError("Incomplete or oversized TOPRGU trial")
    head, run = raw[:-len(warm.STOP)].split(warm.START, 1)
    initial, setup = _registers(head)
    if (initial != [(b"reset", 1, 0, 0, BUDGET[name], BUDGET[name]*10**6)]
            or len(setup.splitlines()) != 2):
        raise RuntimeError("Unexpected initial register state")
    trial = dict(state, boots=[], base_unchanged=True)
    if name == "control":
        runs = run.split(warm.STOP + warm.RESET)
        if len(runs) != 2:
            raise RuntimeError("Expected two starts on one virtual card")
        reset, post = _registers(runs[1].split(warm.START, 1)[0])
        if post != warm.READY or len(reset) != 1:
            raise RuntimeError("Unexpected control restart")
        runs[1] = runs[1].split(warm.START, 1)[1]
    else:
        expired = name == "expired"
        zero, linux = run.split(watch_trace.EXPIRED if expired else guest_trace.RESET)
        rgu, zero = _registers(zero)
        if expired:
            if (len(rgu) != 1 or rgu[0][:2] != (b"expired", 1)
                    or rgu[0][3:] != (0, 0, state["initial"]["due"])):
                raise RuntimeError("Missing inherited expiry")
            trial["expiry_ns"] = rgu[0][2]
        elif rgu:
            raise RuntimeError("Unexpected watchdog operation from Zero")
        idle = idle_card.validate(setup + zero)
        idle["touch_transfers"] = cold._check_dma(zero, state["frames"], expected=state["frames"])
        trial["reader_io"] = idle
        marker, tail = linux.split(b"zero_rgu reset ", 1)
        first, rest = tail.split(b"\n", 1)
        reset, _ = _registers(b"zero_rgu reset " + first + b"\n")
        runs = [marker + rest]
    if (len(reset) != 1 or reset[0][:2] != (b"reset", 2) or reset[0][3:] != (0, 0, 0)
            or len(boots) != len(runs)):
        raise RuntimeError("Unexpected subsequent reset state")
    card = None
    for i, (run, (sample, data, slot)) in enumerate(zip(runs, boots)):
        epoch = 1 if name == "control" and not i else 2
        observed = dict(sample, reset_ns=0 if epoch == 1 else reset[0][2])
        card = _one(setup, run, observed, data, slot, tree, name, epoch, card)
        trial["boots"].append(observed)
    return trial
