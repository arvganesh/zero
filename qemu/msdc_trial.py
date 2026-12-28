"""Check guest-visible p8 data and compare both AO5 first-page mappings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import tempfile
import time

from . import msdc_trace, stock_geometry as stock, toprgu_return as trial, toprgu_trace as trace, warm_return as warm

RAM, BLOCK = msdc_trace.RAM, msdc_trace.BLOCK
EARLY = b":sy51:sy51"
DIRECTORY = 298579
FIELDS = ("mdp-transactions", "mdp-writebacks", "mdp-writeback-skips", "mdp-writeback-failures")


def _qtest(channel, wire, op, addr, value=None):
    extra = "" if value is None else f" {value:#x}"
    channel.sendall(f"{op} {addr:#x}{extra}\n".encode())
    line = wire.readline(128)
    if value is not None and line == b"OK\n":
        return
    if value is None and re.fullmatch(rb"OK 0x[0-9a-f]+\n", line):
        return int(line[3:], 16)
    raise RuntimeError("Unexpected QTest response")


def _stopped(binary, folder, disk):
    # A separate, permanently stopped VM. No probe writes in any live run.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        image = _link(work, disk)
        host, peer = socket.socketpair()
        with host, peer, host.makefile("rb") as wire, warm._machine(
                binary, work, image, None, None, None, None, dispatch=trial.Empty(), panel_peer=peer,
                invalid_mem=True) as (vm, _, memory):
            host.settimeout(4)
            mon = trial.Monitor(vm, seconds=15)
            overlay = mon.checkpoint("prelaunch")
            result = []
            for off in (0x20e0, 0xe0):
                addr = RAM + off
                _qtest(host, wire, "writel", addr, 29620)
                _qtest(host, wire, "writel", addr + 4, 0x00100018)
                result.append(dict(inode=_qtest(host, wire, "readl", addr),
                                   word=_qtest(host, wire, "readl", addr+4),
                                   length=_qtest(host, wire, "readw", addr+4),
                                   name_length=_qtest(host, wire, "readb", addr+6),
                                   in_ram=memory[off:off+8] == bytes.fromhex("b473000018001000")))
            if mon.checkpoint("prelaunch") != overlay or mon.resets:
                raise RuntimeError("Control machine ran")
            mon.finished = True
            mon.command("quit")
            if vm.wait(timeout=5):
                raise RuntimeError("QTest did not terminate")
        return result, (work / "trace").read_bytes()


def _link(work, disk):
    for f in ("tee.img", "u-boot.bin", "bl2.img", disk.name):
        os.link(disk.parent / f, work / f)
    return work / disk.name


def _boot(binary, folder, disk, *, full=False):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        image = _link(work, disk)
        inputs = (None,)*4
        extra = ("-trace", "enable=qmp_enter_query_name", "-trace", "enable=arm_psci_call",
                 "-trace", "enable=watchdog_perform_action")
        with warm._machine(binary, work, image, *inputs, dispatch=trial.Empty(),
                           extra=extra, invalid_mem=True) as vm:
            mon, wire, overlay, row = trial._start(*vm[:2], work, vm[2], inputs, "control")
            if full:
                info, data, slot = trial._boot(mon, wire, work, overlay, vm[2], continuous=True)
            else:
                deadline = time.monotonic() + 40
                while not trace.FAIL.search(wire.data) and EARLY not in wire.data:
                    if time.monotonic() > deadline or (work / "trace").stat().st_size > warm.TRACE_LIMIT:
                        raise RuntimeError("Unbounded stock observation")
                    if select.select([wire.uart], [], [], .05)[0]:
                        wire.recv(16384)
                    if not mon.command("query-status")["running"]:
                        raise RuntimeError("Guest stopped")
                    if mon.field("now-ns") >= 14 * trace.SECOND:
                        break
                mon.command("stop")
                if mon.checkpoint("paused") != overlay:
                    raise RuntimeError("Unexpected card change")
                info, data, slot = mon.sample(), wire.drain(), b""
            row["display"] = {k: mon.command("qom-get", path=warm.PANEL, property=k) for k in FIELDS}
            mon.finished = True
            mon.command("quit")
            if vm[0].wait(timeout=5) or mon.resets or mon.watchdogs:
                raise RuntimeError("Unexpected stock restart")
        if not 0 < (work / "trace").stat().st_size <= warm.TRACE_LIMIT:
            raise RuntimeError("Unexpected trace size")
        return row, info, data, slot, (work / "trace").read_bytes()


def _control(sample, raw, legacy):
    good = dict(inode=29620, word=0x100018, length=24, name_length=16, in_ram=True)
    bad = dict(good, length=0, name_length=0, in_ram=False)
    failures = [line for line in raw.splitlines() if line.startswith(b"Invalid ")]
    expected = [(20, 2), (22, 1)] if legacy else []
    matches = [msdc_trace.INVALID.fullmatch(line) for line in failures]
    if (sample != [good, bad if legacy else good] or not all(matches)
            or [(int(m[1], 16), int(m[2])) for m in matches] != expected
            or trace.warm.START in raw or len(list(stock.IO.finditer(raw))) != 2):
        raise RuntimeError("Stopped control or access-width mismatch")
    return dict(neighbor=sample[0], first=sample[1], cpu_stopped=True, rejected=len(matches))


def _case(row, info, data, slot, raw, tree):
    checks, clean = msdc_trace.validate(raw)
    if (row["frames"] != 0 or row["model"] != dict(boot_area_bytes=4194304, in_memory=True)
            or row["initial"] != dict(now=0, due=0, expired=0, trim_commands=0, trim_bytes=0)
            or row["display"]["mdp-writeback-failures"] or row["display"]["mdp-writeback-skips"]):
        raise RuntimeError("Unexpected initial guest or display state")
    checks.update(display=row["display"])
    if slot:
        boot = msdc_trace.full_boot(clean, info, data, slot, tree)
        reference = json.loads((trial.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
        trial._check_boot(boot, reference, False, False)
        if checks["rejected_fields"]:
            raise RuntimeError("Mailbox rejected guest accesses after fix")
        return dict(checks, outcome="sys99", boot=boot)
    stock._io(clean, True)
    if (info["expired"] or info["trim_commands"] or info["trim_bytes"] or not 0 < info["now"] < info["due"]
            or clean.count(trace.warm.START) != 1 or data.count(stock.MOUNT) != 1
            or data.count(b"Linux version ") != 1 or data.count(b"U-Boot 2019.04-") != 1):
        raise RuntimeError("Unexpected boot before service milestone")
    if trace.FAIL.search(data):
        outcome = "guest failure"
    elif EARLY in data:
        stock._serial(data, True, boot_mib=4)
        outcome = "sy51"
    else:
        outcome = "stalled"
    return dict(checks, outcome=outcome,
                loader_failure=b"error while loading shared libraries:" in data,
                kernel_panic=b"Kernel panic" in data)


def _group(binary, legacy, tree):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        before = stock._digest(disk)
        with disk.open("rb") as src:
            if os.pread(src.fileno(), 8, stock.P8.start + DIRECTORY * BLOCK + 224) != bytes.fromhex("b473000018001000"):
                raise RuntimeError("Unexpected archived directory layout")
        group = dict(control=_control(*_stopped(binary, folder, disk), legacy), early=[])
        for _ in range(6):
            group["early"].append(_case(*_boot(binary, folder, disk), tree))
        if not legacy:
            group["late"] = _case(*_boot(binary, folder, disk, full=True), tree)
        if stock._digest(disk) != before:
            raise RuntimeError("Synthetic base changed")
        return dict(group, base_unchanged=True)


def _check_reads(item, legacy):
    if (item["system_writes"] != 0 or item["dma_matches_archive"] is not True
            or item["immediate_readback_matches"] is not True or not 0 < item["commands"] <= item["segments"]
            or item["bytes"] < item["segments"] * 512 or item["bytes"] % 512
            or item["pending_bytes_at_pause"] % 512 or item["pending_bytes_at_pause"] < 0
            or any(not 0 <= x < stock.P8.size // BLOCK for x in item["page_zero"])
            or any(r["block"] not in item["page_zero"] or not 208 <= r["offset"] < 240
                   or r["width"] not in (1, 2) or r["count"] < 1 for r in item["rejected_fields"])
            or (not legacy and item["rejected_fields"])):
        raise RuntimeError("Invalid volume readback")


def check_result(report):
    if (report["firmware"] != "5.20.3" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["recovery"] != "unverified"
            or report["temporary_boot"] != "unverified" or report["verified_backup_bytes"] != 0
            or report["home_verified"] is not False or report["comparison_stock_only"] is not True):
        raise RuntimeError("Invalid simulator scope")
    reference = json.loads((trial.ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    for name in ("legacy", "corrected"):
        legacy = name == "legacy"
        group = report[name]
        good = dict(inode=29620, word=0x100018, length=24, name_length=16, in_ram=True)
        expect = dict(good, length=0, name_length=0, in_ram=False) if legacy else good
        if (group["control"] != dict(neighbor=good, first=expect, cpu_stopped=True, rejected=2 if legacy else 0)
                or group["base_unchanged"] is not True or len(group["early"]) != 6 or ("late" in group) == legacy):
            raise RuntimeError("Missing paired startup control")
        for item in group["early"] + ([] if legacy else [group["late"]]):
            _check_reads(item, legacy)
            if item["display"]["mdp-writeback-failures"] or item["display"]["mdp-writeback-skips"]:
                raise RuntimeError("Unexpected display writeback results")
        for item in group["early"]:
            if (item["outcome"] not in ("guest failure", "stalled", "sy51")
                    or ((item["kernel_panic"] or item["loader_failure"]) and item["outcome"] != "guest failure")
                    or (not legacy and item["outcome"] != "sy51")):
                raise RuntimeError("Failed corrected startup or incorrect observation")
        if not legacy:
            if group["late"]["outcome"] != "sys99":
                raise RuntimeError("Missing late milestone")
            trial._check_boot(group["late"]["boot"], reference, False, False)

    returns = report["reader_returns"]
    archived = json.loads((trial.ROOT / "docs/toprgu-return.json").read_bytes())
    if (returns["reader_sha256"] != archived["reader_sha256"]
            or set(returns["cases"]) != {"expired", "confirmed"}):
        raise RuntimeError("Unexpected reader build or return path")
    for key, value in returns["cases"].items():
        _check_reads(value["reads"], False)
        trial._check_case(key, value["result"], reference)


def _return_case(key, case, tree):
    row, boots, raw = case
    checks, clean = msdc_trace.validate(raw, return_boot=True)
    return dict(reads=checks, result=trace.validate(key, row, boots, clean, tree))


def _returns(binary):
    layout, image, tree, _, shelf = trial.cold._reader(guest_return=True)
    inputs = layout, image, tree, shelf
    cases = {}
    for key in ("confirmed", "expired"):
        cases[key] = _return_case(key, trial._case(binary, inputs, key, invalid_mem=True), tree)
    return dict(reader_sha256=hashlib.sha256(image).hexdigest(), cases=cases)


def _report(legacy, corrected, returns):
    report = dict(firmware="5.20.3", synthetic=True, hardware_ready=False, recovery="unverified",
                  temporary_boot="unverified", verified_backup_bytes=0, home_verified=False,
                  comparison_stock_only=True, legacy=legacy, corrected=corrected, reader_returns=returns)
    check_result(report)
    return report


def run(legacy, corrected):
    import amaro
    stock.layout.audit(stock_report=None, partition_report=None)
    tree = amaro.LIVE_DTB.read_bytes()
    return _report(_group(legacy.resolve(strict=True), True, tree),
                   _group(corrected.resolve(strict=True), False, tree), _returns(corrected.resolve(strict=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--corrected", type=Path, required=True)
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))
