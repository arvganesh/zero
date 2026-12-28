"""Observe stock takeover of a virtual TOPRGU deadline and late stock writes.

The guest sees only a generated disk and private simulator memory. A second
boot of the direct stock control reuses only its temporary snapshot.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import select
import tempfile
import time

from . import (guest_return as guest, high_trial as high, ram_map, stock_geometry as stock,
               stock_return as cold, warm_return as warm, watch_return as watch, toprgu_trace as trace)


BUDGET, SECOND = trace.BUDGET, trace.SECOND
ROOT = Path(__file__).resolve().parents[1]


class Monitor(watch.Monitor):
    interrupting = False

    def event(self, answer):
        if self.interrupting and answer.get("event") == "RESET":
            if self.resets or answer.get("data") != {"guest": False, "reason": "host-qmp-system-reset"}:
                raise RuntimeError("Unexpected control reset")
            self.resets += 1
            self.interrupting = False
        else:
            super().event(answer)

    def sample(self):
        def field(name):
            return self.command("qom-get", path="/machine/soc", property="zero-rgu-" + name)
        if self.field("pending") or self.field("arms") or self.field("expirations"):
            raise RuntimeError("Independent simulator timer must remain disabled")
        parent = "/machine/unattached"
        card, = [parent + "/" + x["name"] for x in self.command("qom-list", path=parent)
                 if x["type"] == "child<emmc>"]

        def emmc(key):
            return self.command("qom-get", path=card, property=key)

        if emmc("trim") is not True:
            raise RuntimeError("Expected a TRIM-capable virtual card")
        return dict(now=self.field("now-ns"), due=field("deadline-ns"), expired=field("expirations"),
                    trim_commands=emmc("trim-commands"), trim_bytes=emmc("trim-bytes"))


class Empty:
    """Leave all simulated guest RAM unstaged for the stock control."""
    @staticmethod
    def stage(memory):
        if any(memory[ram_map.DTB-high.RAM:ram_map.DTB_LIMIT-high.RAM]):
            raise RuntimeError("Expected a fresh DTB slot")


def _start(vm, uart, folder, memory, inputs, name):
    mon, wire = Monitor(vm, seconds=60), warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    warm._firmware(folder, memory)
    initial = mon.sample()
    if initial["due"] - initial["now"] != BUDGET[name] * 10**6 or initial["expired"]:
        raise RuntimeError("Unexpected initial TOPRGU clock")
    model = stock._boot_model(mon.command, 4)
    if name == "control":
        mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
        mon.command("cont")
        frames = 0
    else:
        warm._select_once(memory)
        seed = high._digest(memory, high.RAM, high.LOW_END)
        protected = high._loaded(memory, seed, *inputs)
        reader = guest.Reader(mon, wire, folder, memory, protected)
        mon.command("cont")
        reader.begin(inputs[-1])
        if name == "confirmed":
            guest._confirm(mon, reader, folder)
            frames = reader.frames + 1
        else:
            # Standby with a responsive reader and no simulated boot mailbox.
            reader.tap(guest.CANCEL)
            reader.line(b"RETURN cancelled")
            reader.console.screen(1, name="Home")
            reader.show("home")
            reader.line(b"POWER standby key", b"z")
            reader.show("sleep", asleep=True)
            frames = reader.frames
            state = mon.sample()
            if state["due"] != initial["due"] or state["due"] - state["now"] < SECOND:
                raise RuntimeError("Insufficient standby interval")
            mon.armed = mon.expect_watchdog = True
            while not mon.resets:
                mon.event(mon.message())
            mon.command("trace-event-set-state", name="memory_region_ops_*", enable=False)
            if not mon.command("query-status")["running"]:
                raise RuntimeError("Stock required host resume")
    return mon, wire, overlay, dict(frames=frames, initial=initial, model=model)


def _boot(mon, wire, folder, overlay, memory, *, continuous=False, extended=False):
    mon.deadline = time.monotonic() + (135 if extended else 95)
    while stock.MOUNT not in wire.data:
        if time.monotonic() >= mon.deadline or (folder / "trace").stat().st_size > warm.TRACE_LIMIT:
            raise RuntimeError("No bounded stock mount")
        if select.select([wire.uart], [], [], .1)[0]:
            wire.recv(16384)
        # Drain QMP promptly even when a stalled kernel sends no UART output.
        if not mon.command("query-status")["running"] or trace.FAIL.search(wire.data):
            raise RuntimeError("Failed stock startup")
    if continuous:
        # Timestamp the first mount in the trace without pausing either
        # virtual CPU during Linux's transition into the real root.
        mon.command("query-name")
        if mon._media(mon.command("query-block")) != overlay:
            raise RuntimeError("Changed card during continuous startup")
    else:
        mon.command("stop")
        if mon.checkpoint("paused") != overlay:
            raise RuntimeError("Changed virtual card at first mount")
    early = wire.drain()
    mounted = mon.sample()
    pos = ram_map.DTB - high.RAM
    slot = memory[pos:pos + (ram_map.DTB_LIMIT - ram_map.DTB)]
    if not continuous:
        mon.command("cont")
    while True:
        if time.monotonic() >= mon.deadline or (folder / "trace").stat().st_size > warm.TRACE_LIMIT:
            raise RuntimeError("Unbounded late stock observation")
        if select.select([wire.uart], [], [], .07)[0]:
            wire.recv(16384)
        if trace.FAIL.search(wire.data):
            raise RuntimeError("Stock failure after system mount")
        elapsed = mon.field("now-ns") - mounted["now"]
        if elapsed >= (66 if extended else 35) * SECOND and b":sys99:sys99" in wire.data:
            break
        if elapsed >= (69 if extended else 42) * SECOND:
            raise RuntimeError("Stock service startup stalled before sys99")
    mon.command("stop")
    if mon.checkpoint("paused") != overlay:
        raise RuntimeError("Stock changed the virtual overlay")
    final = mon.sample()
    data = wire.drain()
    return dict(mounted=mounted, final=final, early_bytes=len(early)), data, slot


def _observe(vm, uart, memory, folder, inputs, name):
    mon, wire, overlay, row = _start(vm, uart, folder, memory, inputs, name)
    boots = [_boot(mon, wire, folder, overlay, memory)]
    if name == "control":
        # Only the standalone stock case permits a host interruption.
        mon.interrupting = True
        warm.Monitor.command(mon, "system_reset")
        while mon.interrupting:
            mon.event(mon.message())
        if mon.checkpoint("prelaunch") != overlay or mon.sample()["due"]:
            raise RuntimeError("Control reset changed media or kept a deadline")
        warm._firmware(folder, memory)
        if wire.drain() != boots[0][1]:
            raise RuntimeError("Unexpected UART activity during reset")
        wire.data.clear()
        mon.command("cont")
        boots.append(_boot(mon, wire, folder, overlay, memory))
    mon.finished = True
    mon.command("quit")
    if vm.wait(timeout=5) or mon.resets != 1 or mon.watchdogs != int(name == "expired"):
        raise RuntimeError("Unexpected reset or shutdown")
    row.update(host_resets=int(name == "control"), guest_resets=int(name != "control"),
               watchdogs=mon.watchdogs)
    return row, boots


def _case(binary, inputs, name, *, invalid_mem=False):
    extra = ("-global", f"mt8113.zero-inherited-ms={BUDGET[name]}", "-trace", "enable=arm_psci_call",
             "-trace", "enable=watchdog_perform_action")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        with warm._machine(binary, folder, disk, *inputs, extra=extra, invalid_mem=invalid_mem,
                           dispatch=Empty() if name == "control" else None) as vm:
            row, boots = _observe(*vm, folder, inputs, name)
        path = folder / "trace"
        if not 0 < path.stat().st_size <= warm.TRACE_LIMIT:
            raise RuntimeError("Unexpected TOPRGU trace size")
        if cold._identity(disk) != identity or stock._digest(disk) != digest:
            raise RuntimeError("Generated stock base changed")
        return row, boots, path.read_bytes()


def _check_boot(result, control, expired, repeat, *, prepared=None, extended=False):
    mounted, end = result["mounted"], result["final"]
    create_p5 = not repeat and prepared is None
    update = not repeat and prepared != "present"
    discard_parts = set()
    if create_p5:
        discard_parts.add("5")
    if not repeat:
        discard_parts.add("9")
    if update:
        discard_parts.add("7")
    start, enabled = result["reset_ns"], result["enabled_ns"]
    reloads = result["reload_ns"]
    workers, low, high = (4, 66, 71) if extended else (2, 35, 44)
    if (dict(result["early"], base_unchanged=True) != control or "base_unchanged" in result["early"]
            or result["boot_areas"] != [4 << 20] * 2 or result["varlocal_created"] is not (not repeat)
            or result["pdata_created"] is not create_p5 or result["version_created"] is not update
            or result["library_blocks_read"] != dict.fromkeys(trace.LIBRARIES, True)
            or result["sys99"] is not True or len(reloads) != workers + 1
            or not start < enabled <= reloads[0] <= mounted["now"] < reloads[1] < reloads[-1] <= end["now"]
            or not low * SECOND <= end["now"] - mounted["now"] < high * SECOND
            or result["hardware_tree"] != dict(bytes=86144, watchdog_route_matches=True,
                                               different_from_reader_tree=True, status_changes=7,
                                               storage_binding="mediatek,mt8518-mmc")):
        raise RuntimeError("Unexpected stock milestones or readback")
    if len(result["worker_us"]) != workers:
        raise RuntimeError("Missing periodic service")
    for a, b, us in zip(reloads, reloads[1:], result["worker_us"]):
        if not 14_000_000 < us < 17_000_000 or abs(b - a - us * 1000) > SECOND // 4:
            raise RuntimeError("Linux and virtual timer clocks disagree")
    for sample, last in ((mounted, reloads[0]), (end, reloads[-1])):
        if (sample["due"] != last + trace.PERIOD or sample["now"] >= sample["due"]
                or sample["expired"] != int(expired)):
            raise RuntimeError("Unexpected countdown state")
    late = result["late"]
    if set(late) != ({"5", "9", "10"} | discard_parts):
        raise RuntimeError("Unexpected late partition coverage")
    cmds, total = 0, 0
    for index, kinds in late.items():
        if set(kinds) != {"write", "discard"}:
            raise RuntimeError("Missing stock transfer class")
        for row in kinds.values():
            n, size, used = row["requests"], row["total_bytes"], row["unique_bytes"]
            if (any(type(i) is not int for i in (n, size, used)) or not 0 <= n * 512 <= size
                    or not 0 <= used <= min(size, trace.PARTS[int(index)].size)
                    or bool(n) != bool(size) or bool(n) != bool(used) or used % 512 or size % 512):
                raise RuntimeError("Unexpected write accounting")
        discard = kinds["discard"]
        commands = 0 if index not in discard_parts else 11 if index == "7" else 7
        unique = trace.PARTS[int(index)].size if commands else 0
        expected = unique + (4096 if commands == 7 else 0)
        if (discard != dict(requests=commands, unique_bytes=unique, total_bytes=expected)
                or bool(kinds["write"]["requests"]) == (index == "7")):
            raise RuntimeError("Unexpected data write or discard coverage")
        cmds += commands
        total += expected
    if ((end["trim_commands"] - mounted["trim_commands"], end["trim_bytes"] - mounted["trim_bytes"])
            != (cmds, total)):
        raise RuntimeError("TRIM counters disagree with virtual requests")


def check_result(report):
    control = json.loads((ROOT / "docs/zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["recovery"] != "unverified"
            or report["temporary_boot"] != "unverified" or report["hardware_expiry_verified"] is not False
            or report["home_verified"] is not False or report["verified_backup_bytes"] != 0
            or report["firmware"] != "5.20.3" or report["user_area_bytes"] != stock.SIZE
            or report["profile"] != "sim-stock-return" or set(report["cases"]) != set(BUDGET)
            or not re.fullmatch("[0-9a-f]{64}", report["reader_sha256"])):
        raise RuntimeError("Unexpected virtual watchdog scope")
    for name in BUDGET:
        _check_case(name, report["cases"][name], control)


def _check_case(name, case, control):
    ms = BUDGET[name]
    direct, expired = name == "control", name == "expired"
    boots = case["boots"]
    if (len(boots) != 1 + int(direct) or case["base_unchanged"] is not True
            or case["model"] != dict(boot_area_bytes=4 << 20, in_memory=True)
            or case["initial"] != dict(now=0, due=ms * 10**6, expired=0, trim_commands=0, trim_bytes=0)
            or case["host_resets"] != int(direct) or case["guest_resets"] != int(not direct)
            or case["watchdogs"] != int(expired) or case["frames"] != (0 if direct else 4 if expired else 14)
            or ("reader_io" in case) == direct or ("expiry_ns" in case) != expired):
        raise RuntimeError("Unexpected first boot or virtual reset")
    if not direct and case["reader_io"] != dict(snapshot_setup_writes=2, guest_block_reads=0,
                                               guest_block_writes=0, msdc_mmio=0, hardware_ready=False,
                                               touch_transfers=6 if expired else 22):
        raise RuntimeError("Unexpected reader activity")
    reset = boots[0]["reset_ns"]
    if direct:
        if reset or boots[1]["reset_ns"] != boots[0]["final"]["now"]:
            raise RuntimeError("Expected a paused stock interruption")
    elif expired:
        if not case["initial"]["due"] <= case["expiry_ns"] <= reset < case["initial"]["due"] + SECOND:
            raise RuntimeError("Expiry did not cause a prompt reset")
    elif not 0 < reset < case["initial"]["due"]:
        raise RuntimeError("Missed explicit return")
    before = case["initial"]
    for i, boot in enumerate(boots):
        if any(before[key] != boot["mounted"][key] for key in ("trim_commands", "trim_bytes")):
            raise RuntimeError("Unexpected discard before dm-0")
        _check_boot(boot, control, expired, bool(i))
        before = boot["final"]


def _report(cases, reader):
    report = dict(simulation="passed", synthetic=True, hardware_ready=False,
                  hardware_expiry_verified=False, recovery="unverified", temporary_boot="unverified",
                  home_verified=False, verified_backup_bytes=0, firmware="5.20.3",
                  user_area_bytes=stock.SIZE, profile="sim-stock-return", reader_sha256=reader, cases=cases)
    check_result(report)
    return report


def run(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    binary = Path(qemu).resolve(strict=True)
    layout, image, tree, _, shelf = cold._reader(guest_return=True)
    inputs = layout, image, tree, shelf
    cases = {}
    for name in BUDGET:
        cases[name] = trace.validate(name, *_case(binary, inputs, name), tree)
    return _report(cases, hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
