"""Run an isolated Zero boot and recovery rehearsal on this Mac. No device I/O."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from qemu import (book_image, entry_audit, handoff_trial, inspect_ao5, native_image, ram_map, ram_shelf,
                  readiness_hw, watchdog)
from stock.arm32 import backup_audit, layout


def partition_check():
    return layout.audit()


def memory_check(image, path):
    try:
        if not path.is_file() or path.stat().st_size > 1 << 20:
            return dict(status="unavailable")
        ranges = [(s["start"], s["end"], "image") for s in image["segments"]]
        ranges += [(native_image.FAULT_AREA, native_image.STACK, "kernel fault record"),
                   (0x40300000, 0x41000000, "stacks and display buffers"),
                   (0x41000000, 0x41000000 + 1272 * 1696, "panel staging")]
        conflicts = inspect_ao5.live_collisions(path.read_text(), ranges)
        return dict(status="collision" if conflicts else "no recorded overlap",
                    collisions=[dict(bytes=end-start, region=name, owner=owner)
                                for start, end, name, owner in conflicts])
    except (OSError, ValueError):
        return dict(status="unavailable")


def boot(args, *, halted=False, shelf_records=None):
    # Bound each trial independently. A wedged guest cannot run the fallback.
    try:
        result = subprocess.run([*args, "-display", "none", "-serial", "stdio", "-nic", "none",
                                 *(["-S"] if halted else [])], input=b"rznq", capture_output=True,
                                timeout=.6 if halted else 20)
    except subprocess.TimeoutExpired:
        return "timeout"
    if result.returncode:
        raise RuntimeError("QEMU exited unexpectedly")
    if result.stdout.startswith(b"ROM ERROR header"):
        return "rejected"
    transcript = iter(result.stdout.splitlines())
    start = [b"PASS EL0", b"PASS ARM32", b"PASS AO5"]
    if shelf_records is None:
        start.insert(0, b"PASS ROM eMMC FIT ARM32 AO5 DTB")
    else:
        marker = f"PASS RAM shelf records={shelf_records}".encode()
        if marker not in result.stdout.splitlines() or b"ERROR" in result.stdout:
            raise RuntimeError("Missing or invalid RAM shelf")
        start.append(marker)
    for prefix in (*start, b"ROOM Home", b"ROOM Read", b"POWER standby key", b"POWER resumed", b"DONE micro"):
        if not any(line.startswith(prefix) for line in transcript):
            raise RuntimeError(f"Missing native milestone {prefix.decode()}")
    return "read, sleep, wake, exit"


def trace_counts(path):
    """Count the two captured MMC windows as well as the emulated device name."""
    if not 0 < path.stat().st_size <= 16 << 20:
        raise RuntimeError("Missing or oversized MMIO trace")
    total = storage = 0
    for line in path.read_bytes().splitlines():
        if not line.strip():
            continue
        match = re.search(rb"memory_region_ops_(read|write) .*?addr 0x([0-9a-fA-F]+) ", line)
        if match is None:
            raise RuntimeError("Unrecognized MMIO trace entry")
        total += 1
        address = int(match[2], 16)
        if (0x11230000 <= address < 0x11231000 or 0x11CD0000 <= address < 0x11CD1000
                or b"amaro-msdc" in line):
            storage += 1
    if not total:
        raise RuntimeError("Inactive MMIO trace")
    return dict(events=total, mmc=storage)


def diskless(folder, card_args):
    """Verify that the same tracing setup sees card I/O only in the positive control."""
    import amaro
    control, direct = folder / "control.log", folder / "diskless.log"

    def tracing(path):
        escaped = str(path).replace(",", ",,")
        return ["-trace", f"enable=memory_region_ops_*,file={escaped}"]

    # The damaged header reaches card I/O but stops before loading a whole ELF.
    i = card_args.index("-drive")
    bad = card_args[:i] + book_image.drive(folder / "invalid.raw") + card_args[i+2:]
    if boot(bad + tracing(control)) != "rejected" or not trace_counts(control)["mmc"]:
        raise RuntimeError("No emulated MMC activity in positive control")
    ram = folder / "ram-reader"
    ram.mkdir()
    args = amaro.reading_room(ram, amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
    if any(opt in args for opt in ("-drive", "-blockdev", "-bios")) or (ram / "room.raw").exists():
        raise RuntimeError("Diskless guest has an unexpected storage dependency")
    elf = (ram / "reader.elf").read_bytes()
    image = native_image.audit(elf, ram_shelf=True)
    size = (ram / "shelf.bin").stat().st_size
    iomem = amaro.LIVE_DTB.with_name("iomem.txt")
    saved = iomem.read_text() if iomem.is_file() and iomem.stat().st_size <= 1 << 20 else None
    layout = ram_map.validate((ram / "tree.dtb").read_bytes(), elf, size, iomem=saved)
    count = (size - ram_shelf.HEADER) // ram_shelf.PAGE
    outcome = boot(args + tracing(direct), shelf_records=count)
    observed = trace_counts(direct)
    if outcome != "read, sleep, wake, exit" or observed["mmc"]:
        raise RuntimeError("Diskless trial failed or accessed the emulated MMC")
    handoff = handoff_trial.run(ram, args)
    if handoff["reader_sha256"] != image["sha256"]:
        raise RuntimeError("Diskless reader changed during handoff trials")
    from qemu import dma_trial, touch_trial
    dma = dma_trial.run(ram, args, amaro.OUT / "room.atlas")
    if dma["reader_sha256"] != image["sha256"]:
        raise RuntimeError("Diskless reader changed during DMA trials")
    touch = touch_trial.run(ram, args)
    if touch["reader_sha256"] != image["sha256"]:
        raise RuntimeError("Diskless reader changed during touch trials")
    return dict(profile=image["profile"], sha256=image["sha256"], records=count, outcome=outcome,
                handoff=handoff, touch=touch, dma=dma,
                shelf=layout["shelf"], stock_memory_checked=layout["stock_linux"] is not None,
                mmc_events=observed["mmc"], control_mmc_detected=True,
                hardware_ready=False)


def rehearse(folder, args):
    # Only ever reference two disposable regular card files created in this run.
    good = folder / "room.raw"
    attachment = book_image.drive(good)
    pos = args.index("-drive")
    if args[pos:pos+2] != attachment or "-bios" not in args or "-kernel" in args:
        raise ValueError("Expected a native emulator ROM and a generated snapshot")
    baseline = good.stat().st_mtime_ns
    success = "read, sleep, wake, exit"
    if boot(args) != success:
        raise RuntimeError("No known good simulated reader")
    bad = folder / "invalid.raw"
    book_image.create(bad, fit=b"BAD!" + bytes(508), records=[(0, b"invalid")])
    broken = args[:pos] + book_image.drive(bad) + args[pos+2:]
    trials = {}
    for name, candidate, halted, expected in [
            ("damaged_header", broken, False, "rejected"),
            ("stalled_cpu", args, True, "timeout")]:
        outcome = boot(candidate, halted=halted)
        if outcome != expected:
            raise RuntimeError(f"Unexpected result for {name}")
        # Return to the previously tested snapshot in a fresh process.
        if boot(args) != success or good.stat().st_mtime_ns != baseline:
            raise RuntimeError("Snapshot recovery failed")
        trials[name] = dict(outcome=outcome, fallback=success)
    return trials


def recovery_checks(*, stock_geometry=False, reassembly=False, bellatrix_qemu=None):
    """These virtual checks never count as recovered hardware or private backup bytes."""
    if stock_geometry and not bellatrix_qemu:
        raise ValueError("Stock geometry requires --bellatrix-qemu")
    checks = dict(stock_geometry="not run", reassembly="not run")
    if stock_geometry:
        from qemu import stock_geometry as stock_trial
        checks["stock_geometry"] = stock_trial.run(bellatrix_qemu)
    if reassembly:
        from qemu import reassembly_trial
        checks["reassembly"] = reassembly_trial.run()
    for name, requested in (("stock_geometry", stock_geometry), ("reassembly", reassembly)):
        if not requested:
            continue
        result = checks[name]
        if (not isinstance(result, dict) or result.get("simulation") != "passed"
                or result.get("hardware_ready") is not False or result.get("synthetic") is not True
                or result.get("recovery") != "unverified" or result.get("verified_backup_bytes") != 0
                or result.get("temporary_boot", "unverified") != "unverified"):
            raise RuntimeError("Inconsistent synthetic recovery result")
    return checks


def assess(*, bellatrix_qemu=None, user_backup=None, stock_geometry=False, reassembly=False,
           stock_return=False):
    import amaro
    if stock_return and not bellatrix_qemu:
        raise ValueError("Stock return requires --bellatrix-qemu")
    hw = readiness_hw.report(amaro.LIVE_DTB)
    report = dict(hardware_ready=False, decision="DO NOT FLASH", hardware=hw,
                  partitions=partition_check(), backups=backup_audit.audit(user_backup=user_backup),
                  recovery="unverified", temporary_boot="unverified",
                  simulation="not run", journal="not run", journal_commit="not run", panel_trial="not run",
                  terminal_faults="not run", return_trial="not run", high_ram="not run",
                  slot_restore="not run", retained_progress="not run", cold_progress="not run",
                  front_light="not run", front_light_map="not run", panel_power="not run", wrot_trial="not run",
                  user_mount="not run", user_store="not run",
                  lid_map="not run", connector_map="not run", cable_trial="not run",
                  usb_map="not run", usb_books="not run", usb_live="not run", usb_fault="not run",
                  boot_once="not run", watchdog_evidence="not run", storage_trial="not run",
                  translated_display="not run", independent_display="not run", pmic_trial="not run")
    report["stock_return"] = "not run"
    report.update(recovery_checks(stock_geometry=stock_geometry, reassembly=reassembly,
                                  bellatrix_qemu=bellatrix_qemu))
    if hw["capture"] != "matched":
        if stock_return:
            raise ValueError("Stock return requires a matched AO5 capture")
        return report
    from qemu import usb_map, watchdog_map
    report["usb_map"] = usb_map.validate(amaro.LIVE_DTB.read_bytes())
    log = amaro.LIVE_DTB.parent.parent / "dmesg.txt"
    from stock.arm32 import user_mount
    report["user_mount"] = user_mount.report()
    if log.exists():
        from qemu import connector_map, lid_map, light_map, panel_power
        report["watchdog_evidence"] = watchdog_map.saved(amaro.LIVE_DTB, log)
        tree, messages = amaro.LIVE_DTB.read_bytes(), log.read_bytes()
        report["front_light_map"] = light_map.validate(tree, messages)
        report["panel_power"] = panel_power.validate(tree, messages)
        if report["panel_power"]["route"] != hw["panel_power_route"]:
            raise RuntimeError("Panel power evidence changed during the rehearsal")
        report["lid_map"] = lid_map.validate(tree, messages)
        if dict(report["lid_map"], probes=None) != hw["lid_route"]:
            raise RuntimeError("Inconsistent lid route")
        report["connector_map"] = connector_map.validate(tree, messages)
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        folder = Path(tmp)
        report["isolated_entry"] = entry_audit.run(folder, amaro.QEMU, amaro.LIVE_DTB)
        report["reset_rehearsal"] = watchdog.run(folder, amaro.QEMU, amaro.LIVE_DTB)
        args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF)
        image = native_image.audit_file(amaro.OUT / "room-arm32.elf")
        report.update(native=image, memory=memory_check(image, amaro.LIVE_DTB.with_name("iomem.txt")))
        report["trials"] = rehearse(folder, args)
        report["diskless"] = diskless(folder, args)
        from qemu import boot_once_trial, iova_trial, return_trial, storage_trial
        report["storage_trial"] = storage_trial.run(amaro.LIVE_DTB)
        report["boot_once"] = boot_once_trial.run(amaro.QEMU, folder / "ram-reader")
        if report["boot_once"]["reader_sha256"] != report["diskless"]["sha256"]:
            raise RuntimeError("Reference reader changed during trial boot recovery")
        report["translated_display"] = iova_trial.run(amaro.LIVE_DTB)
        if report["translated_display"]["reader_sha256"] != report["diskless"]["sha256"]:
            raise RuntimeError("Reference reader changed during translated display trials")
        returning = return_trial.run(amaro.QEMU, amaro.LIVE_DTB, folder / "ram-reader")
        if returning != "not run" and any(
                p["continuation"]["reader_sha256"] != report["diskless"]["sha256"]
                for p in returning["placements"]):
            raise RuntimeError("Reader changed during the returning diagnostic")
        report["return_trial"] = returning
        if report["diskless"]["stock_memory_checked"]:
            from qemu import cold_trial, high_isolation, high_trial, retained_trial, slot_trial
            ram = folder / "ram-reader"
            saved = amaro.LIVE_DTB.with_name("iomem.txt")
            if not saved.is_file() or not 0 < saved.stat().st_size <= 1 << 20:
                raise ValueError("Missing saved AO5 map for relocated reader")
            inputs = (amaro.QEMU, (ram / "tree.dtb").read_bytes(), saved.read_text(),
                      (ram / "shelf.bin").read_bytes(), folder)
            high = high_trial.run(*inputs)
            high["isolation"] = high_isolation.run(*inputs)
            if (high["reader_sha256"] != high["isolation"]["reader_sha256"]
                    or high["reader_sha256"] == report["diskless"]["sha256"]
                    or high["records"] != report["diskless"]["records"]):
                raise RuntimeError("Inconsistent relocated reader or shelf")
            report["high_ram"] = high
            slots = slot_trial.run(*inputs)
            if (slots["reader_sha256"] != high["reader_sha256"]
                    or slots["records"] != high["records"]):
                raise RuntimeError("Fallback differs from the checked high RAM reader")
            report["slot_restore"] = slots
            progress = retained_trial.run(*inputs)
            if (progress["reader_sha256"] != high["reader_sha256"]
                    or progress["records"] != high["records"]
                    or progress["start"] != high["retained"]["start"]):
                raise RuntimeError("Retained journal used a different reader, shelf size or bank")
            report["retained_progress"] = progress
            cold = cold_trial.run(*inputs)
            cold["isolation"] = high_isolation.run(*inputs, store=True)
            if (cold["reader_sha256"] != cold["isolation"]["reader_sha256"]
                    or cold["reader_sha256"] == high["reader_sha256"]
                    or cold["records"] != high["records"]):
                raise RuntimeError("Unexpected simulated storage reader or shelf")
            report["cold_progress"] = cold
            from qemu import light_trial, user_trial
            lighting = light_trial.run(folder, *inputs[1:4])
            if (lighting["reader_sha256"] != cold["reader_sha256"]
                    or lighting["records"] != cold["records"]
                    or lighting["simulation"] != "passed" or lighting["hardware_ready"] is not False):
                raise RuntimeError("Front-light trial does not match the cold reader")
            report["front_light"] = lighting
            volume = user_trial.run(*inputs)
            mount = report["user_mount"]
            if (volume["reader_sha256"] != cold["reader_sha256"]
                    or volume["fallback_sha256"] != high["reader_sha256"]
                    or volume["records"] != high["records"]):
                raise RuntimeError("User store boot used a different reader or shelf")
            if mount["capture"] == "matched" and (
                    volume["p10_start"] != mount["partition_start"]
                    or volume["filesystem_start"] != mount["loop_start"]
                    or volume["protected_prefix_bytes"] != mount["offset_bytes"]
                    or volume["filesystem_blocks"] != mount["loop_sectors"] // 8):
                raise RuntimeError("Simulated filesystem differs from saved mount geometry")
            report["user_store"] = volume
        from qemu import commit_trial, fault_trial, journal_trial, panel_trial
        report["journal"] = journal_trial.run()
        if report["journal"]["reader_sha256"] != report["diskless"]["sha256"]:
            raise RuntimeError("Reader changed during the journal rehearsal")
        report["journal_commit"] = commit_trial.run()
        if report["journal_commit"]["reader_sha256"] != report["diskless"]["sha256"]:
            raise RuntimeError("Reader changed during the save confirmation rehearsal")
        if sys.platform == "darwin":
            report["terminal_faults"] = fault_trial.run()
            if report["terminal_faults"]["reader_sha256"] != report["diskless"]["sha256"]:
                raise RuntimeError("Reader changed during the terminal fault rehearsal")
        report["panel_trial"] = panel_trial.run()
        if report["panel_trial"]["reader_sha256"] != report["diskless"]["sha256"]:
            raise RuntimeError("Reader changed during the panel rehearsal")
        if bellatrix_qemu is not None:
            from qemu import cross_display, pmic_trial, usb_books, usb_live, usb_fault, wrot_trial
            cross = folder / "cross"
            cross.mkdir()
            comparison = cross_display.run(cross, bellatrix_qemu)
            if comparison["reader_sha256"] != report["diskless"]["sha256"]:
                raise RuntimeError("Diskless reference build changed during the rehearsal")
            report["independent_display"] = comparison
            report["wrot_trial"] = wrot_trial.run(bellatrix_qemu)
            power = folder / "power"
            power.mkdir()
            report["pmic_trial"] = pmic_trial.run(power, bellatrix_qemu)
            usb = folder / "usb"
            usb.mkdir()
            report["usb_books"] = usb_books.run(usb, bellatrix_qemu)
            live = folder / "usb-running"
            live.mkdir()
            report["usb_live"] = usb_live.run(live, bellatrix_qemu)
            stalled = folder / "usb-stalled"
            stalled.mkdir()
            report["usb_fault"] = usb_fault.run(stalled, bellatrix_qemu)
            if report["usb_fault"]["reader_sha256"] != report["usb_live"]["kernel_sha256"]:
                raise RuntimeError("Live reader changed during USB watchdog test")
            from qemu import cable_trial
            cable = folder / "cable"
            cable.mkdir()
            checks = cable_trial.run(cable, bellatrix_qemu)
            if (checks["reader_sha256"] == report["usb_live"]["kernel_sha256"]
                    or checks["packets_before_consent"] or checks["hardware_ready"]
                    or checks["simulation"] != "passed"):
                raise RuntimeError("Unexpected cable or local boot result")
            report["cable_trial"] = checks
            if stock_return:
                from qemu import stock_return as cold_start
                restart = cold_start.run(bellatrix_qemu)
                cold_start.check_result(restart, report["stock_geometry"]["ext4"] if stock_geometry else None)
                if restart["reader_sha256"] in (report["high_ram"]["reader_sha256"],
                                                report["independent_display"]["mdp_sha256"]):
                    raise RuntimeError("Expected a distinct high MDP reader")
                if restart["reader_sha256"] != report["wrot_trial"]["reader_sha256"]:
                    raise RuntimeError("Reader changed between WROT fault and stock return trials")
                report["stock_return"] = restart
        report["simulation"] = "passed"
    return report


if __name__ == "__main__":
    os.environ.setdefault("CARGO_TARGET_DIR", "target/readiness")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bellatrix-qemu", type=Path,
                        help="Also compare display output and run the virtual power and USB import tests on Bellatrix4")
    parser.add_argument("--user-backup", type=Path,
                        help="Check a private local user-area backup directory against SHA256SUMS")
    parser.add_argument("--stock-geometry", action="store_true",
                        help="Boot archived 5.20.3 with two generated PW7 layouts on Bellatrix4")
    parser.add_argument("--stock-return", action="store_true",
                        help="Cold-start stock after each high MDP trial on generated media")
    parser.add_argument("--reassembly", action="store_true",
                        help="Replay all three full-size synthetic backup layouts")
    opts = parser.parse_args()
    try:
        result = assess(bellatrix_qemu=opts.bellatrix_qemu, user_backup=opts.user_backup,
                        stock_geometry=opts.stock_geometry, reassembly=opts.reassembly,
                        stock_return=opts.stock_return)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(hardware_ready=False, decision="DO NOT FLASH", error=str(error)), indent=2))
        sys.exit(1)
    print(json.dumps(result, indent=2))
    # Successful rehearsals cannot authorize hardware installation.
    sys.exit(2)
