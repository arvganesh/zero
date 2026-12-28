"""Check the archived Linux mounts with the PW7's measured boot area capacities.

The host reads saved partition metadata only. Both hardware boot areas in this
emulator are synthetic and reside in RAM. A physical dump is never an input.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from stock.arm32 import boot_capacity
from . import dispatch_return, flight_return, stock_geometry as stock, stock_return as cold


def _control(qemu):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        result = stock._start_stock(qemu, folder, disk, True, digest, boot_mib=4)
        if cold._identity(disk) != identity:
            raise RuntimeError("Unexpected change to the stock control")
        return result


def check_result(report, previous, baseline):
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["physical_ownership_verified"] is not False
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["host_resets"] != 0 or report["host_selected"] is not True
            or report["verified_backup_bytes"] != 0 or report["physical_boot_image_used"] is not False
            or report["user_area_bytes"] != stock.SIZE or report["firmware"] != "5.20.3"
            or report["profile"] != "sim-boot-watch" or report["reader_sha256"] != previous["reader_sha256"]):
        raise RuntimeError("Invalid geometry trial scope")
    measured = report["saved_geometry"]
    if (measured != dict(area_sectors=[8192, 8192], sector_bytes=512, area_bytes=[4 << 20] * 2,
                         read_only=[True, True], user_area_bytes=stock.SIZE)
            or any(value is not True for value in measured["read_only"])
            or report["linux_boot_areas"] != measured["area_bytes"]
            or report["control"] != baseline or baseline["partitions"] != 10
            or not baseline["dm0_mounted"] or not baseline["base_unchanged"]
            or baseline["user_store"] != "mounted" or baseline["overlay_write_partitions"] != [10]):
        raise RuntimeError("Mismatched boot areas or control")
    reference = previous["cases"]["ready"]
    for name in ("ready", "interrupted"):
        row = report[name]
        if (row["boot_model"]["boot_area_bytes"] != 4 << 20 or row["boot_model"]["in_memory"] is not True
                or row["stock"] != baseline or row["guest_resets"] != 1
                or row["watchdog_events"] != int(name == "interrupted")
                or row["loader_sha256"] != reference["loader_sha256"]
                or row["io"]["snapshot_setup_writes"] != 2 or row["io"]["hardware_ready"] is not False
                or any(row["io"][field] for field in ("guest_block_reads", "guest_block_writes", "msdc_mmio"))):
            raise RuntimeError("Wrong loader, storage or reset in " + name)
    ready, failed = report["ready"], report["interrupted"]
    t = ready["timer"]
    if (ready["frames"] != 14 or ready["observed"] != reference["observed"]
            or ready["io"]["touch_transfers"] <= 2 or t["arms"] != 1 or t["expirations"] != 0
            or t["budget_ms"] != 4000 or t["accepted"] != 1 or t["pending_after_reset"] is not False
            or not 4_000_000_000 <= t["decision_elapsed_ns"] <= t["reset_elapsed_ns"]
            or t["stock_observed_ns"] <= 0):
        raise RuntimeError("Unexpected confirmed return")
    flight_return._check_case("kernel", failed, baseline, previous)


def run(qemu):
    qemu = Path(qemu).resolve(strict=True)
    measured = boot_capacity.audit()
    if measured["area_bytes"] != [4 << 20, 4 << 20]:
        raise RuntimeError("Model is for two 4 MiB areas only")
    inputs, dispatch = flight_return._inputs()
    control = _control(qemu)
    ready = dispatch_return._case(qemu, inputs, dispatch, boot_mib=4)
    interrupted = flight_return._case(qemu, inputs, dispatch, flight_return.BUDGET["kernel"], boot_mib=4)
    areas = control.pop("linux_boot_areas")
    for row in ready, interrupted:
        if row["stock"].pop("linux_boot_areas") != areas:
            raise RuntimeError("Stock boot area size changed across launches")
    report = dict(simulation="passed", synthetic=True, hardware_ready=False, host_selected=True,
                  temporary_boot="unverified", recovery="unverified", host_resets=0, verified_backup_bytes=0,
                  physical_ownership_verified=False, physical_boot_image_used=False, firmware="5.20.3",
                  user_area_bytes=stock.SIZE, reader_sha256=hashlib.sha256(inputs[1]).hexdigest(),
                  profile="sim-boot-watch", saved_geometry=measured,
                  linux_boot_areas=areas, control=control, ready=ready, interrupted=interrupted)
    docs = Path(__file__).resolve().parents[1] / "docs"
    previous = json.loads((docs / "dispatch-return.json").read_bytes())
    baseline = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    check_result(report, previous, baseline)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
