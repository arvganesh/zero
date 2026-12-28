"""One-shot ARM loader and recovery tests on a private Bellatrix4 simulator.

The loader and its RAM input are built from this checkout and checked local
artifacts. No firmware packing, external disk input or hardware target.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import struct
import tempfile
import time

from . import (dispatch_image as image, entry_audit, guest_return as guest, guest_trace,
               high_trial as high, ram_map, stock_geometry as stock, stock_return as cold,
               warm_return as warm, warm_trace, watch_return as watch, watch_trace)

CASES = dict(ready=0, header=1, kernel=2, tree=3, shelf=4, bad_copy=5, cut_copy=6)
STACK = image.LOADER + 0x10000
RECORD = image.LOADER + 0x1f000
PARK = image.LOADER + 0x100
FILL = b"\xa5"


def _loader(header, cfg=None):
    """Compile the expected lengths and checksums independently of the test mutations."""
    if len(header) != 512 or cfg not in (None, "bad_copy", "cut_copy"):
        raise ValueError("Unexpected loader inputs")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        for name in ("dispatch.rs", "dispatch.S", "dispatch.ld"):
            (folder / name).write_bytes(Path(__file__).with_name(name).read_bytes())
        (folder / "expected.bin").write_bytes(header)
        elf = folder / "dispatch"
        entry_audit.compile_arm(folder / "dispatch.rs", elf, folder / "dispatch.ld",
                                "armv7a-none-eabi", cfg=cfg)
        data = elf.read_bytes()
    layout = entry_audit._audit_arm(data, image.LOADER, STACK, RECORD)
    code = bytearray(STACK - image.LOADER)
    for segment in layout["segments"][:2]:
        pos, size = segment["offset"], segment["file_size"]
        start = segment["start"] - image.LOADER
        code[start:start + size] = data[pos:pos + size]
    if code[256:260] != cold.ENTRY_SPIN:
        raise ValueError("Unexpected loader stop instruction")
    return bytes(code)


def _parcel(raw, case, tree_size, shelf_size):
    if case not in CASES or len(raw) != image.SIZE:
        raise ValueError("Invalid simulation case")
    at = dict(header=511, kernel=image.KERNEL_OFFSET + 0x8000,
              tree=image.TREE_OFFSET + tree_size - 1,
              shelf=image.SHELF_OFFSET + shelf_size - 1).get(case)
    if at is None:
        return raw
    changed = bytearray(raw)
    changed[at] ^= 1
    return bytes(changed)


def _span(memory, base, size):
    offset = base - high.RAM
    if offset < 0 or size < 0 or offset + size > len(memory):
        raise ValueError("Invalid virtual memory bounds")
    return memory[offset:offset + size]


def _place(memory, base, data):
    if _span(memory, base, len(data)) != bytes(len(data)):
        raise RuntimeError("Expected blank simulator RAM")
    offset = base - high.RAM
    memory[offset:offset + len(data)] = data


def _record(code):
    return struct.pack("<4I", 0x31505344, code, code ^ 0xffffffff, 0x21444e45)


class Dispatch:
    def __init__(self, inputs, raw, code, case):
        layout, kernel, tree, _, shelf = inputs
        self.case, self.code = case, code
        # Build the independent destination reference from audited PT_LOADs.
        active = bytearray(image.KERNEL_SIZE)
        for seg in layout["segments"]:
            start = seg["start"] - high.BASE
            pos, size = seg["offset"], seg["file_size"]
            active[start:start + size] = kernel[pos:pos + size]
        self.windows = ((high.BASE, bytes(active), image.KERNEL_SIZE),
                        (ram_map.DTB, bytes(tree), ram_map.DTB_LIMIT - ram_map.DTB),
                        (ram_map.SHELF_START, bytes(shelf), ram_map.SHELF_SIZE))
        self.raw = _parcel(raw, case, len(tree), len(shelf))

    def stage(self, memory):
        _place(memory, image.LOADER, self.code)
        _place(memory, image.BASE, self.raw)
        # Nonzero initial contents prove the loader copies zero-fill areas too.
        for base, payload, _ in self.windows:
            _place(memory, base, FILL * len(payload))

    def _guard(self, memory, record):
        if (_span(memory, image.LOADER, len(self.code)) != self.code
                or _span(memory, image.BASE, len(self.raw)) != self.raw
                or _span(memory, RECORD, 4096) != record.ljust(4096, b"\0")):
            raise RuntimeError("Loader code, input package or result mismatch")

    def verify(self, memory, *, before=False):
        self._guard(memory, b"" if before else _record(CASES[self.case]))
        copied = 0
        for base, payload, size in self.windows:
            count = 0
            if not before:
                if self.case in ("ready", "bad_copy"):
                    count = len(payload)
                if self.case == "cut_copy" and base == high.BASE:
                    count = image.KERNEL_SIZE // 2
            expected = bytearray(payload[:count] + FILL * (len(payload) - count))
            if not before and self.case == "bad_copy" and base == high.BASE:
                expected[0x8000] ^= 1
            # The running reader owns writable kernel state after a successful start.
            if not before and self.case == "ready" and base == high.BASE:
                size = 2 << 20
                del expected[size:]
            if _span(memory, base, size) != expected.ljust(size, b"\0"):
                raise RuntimeError(f"Unexpected destination bytes at {base:#x}")
            copied += count
        return copied

    def protected(self, seed):
        # Compute the expected protected bank digests without reading any
        # post-launch reader RAM. Include unused DTB, shelf and journal space.
        kernel, tree, shelf = self.windows
        def padded(window):
            return window[1].ljust(window[2], b"\0")
        chunks = (padded(tree), kernel[1][:2 << 20], padded(shelf), bytes(ram_map.RETAINED_SIZE))
        return (seed, *(hashlib.sha256(chunk).digest() for chunk in chunks))


def _observe(vm, uart, memory, folder, dispatch, shelf, nonce, *, boot_mib=8):
    case = dispatch.case
    success = case == "ready"
    mon = watch.Monitor(vm, seconds=40)
    wire = warm.Wire(uart)
    overlay = mon.checkpoint("prelaunch")
    geometry = stock._boot_model(mon.command, boot_mib) if boot_mib == 4 else None
    initial = mon.counters()
    watch._initial(initial)
    warm._firmware(folder, memory)
    if memory[watch.SLOT:watch.SLOT+32] != watch._words(nonce):
        raise RuntimeError("Missing one-use startup request")
    dispatch.verify(memory, before=True)
    warm._select_once(memory, dispatch=True)
    seed = high._digest(memory, high.RAM, high.LOW_END)
    reader = guest.Reader(mon, wire, folder, memory, dispatch.protected(seed))
    mon.command("cont")
    if success:
        reader.begin(shelf)
    else:
        for index in range(3):
            while not re.search(r"\bR15=45800100\b", mon.regs()):
                if index or not mon.field("pending"):
                    raise RuntimeError("Missing ARM loader park")
                time.sleep(.005)
            if not mon.command("query-status")["running"]:
                raise RuntimeError("Unexpected VM pause")
            time.sleep(.025)
    count = dispatch.verify(memory)
    if (memory[watch.SLOT:watch.SLOT+32] != watch._words(nonce, success) or not mon.field("pending")
            or high._digest(memory, high.RAM, high.LOW_END) != seed
            or _span(memory, ram_map.RETAINED_START, ram_map.RETAINED_SIZE) != bytes(ram_map.RETAINED_SIZE)):
        raise RuntimeError("Invalid startup mailbox, first RAM bank or progress data")
    warm._firmware(folder, memory)
    observed = dict(code=CASES[case], copied=count, parked_samples=0 if success else 3,
                    pc=None if success else PARK, source_unchanged=True, mailbox_ready=success)
    row = watch._return(vm, mon, wire, folder, overlay, reader,
                        "ready" if success else "stalled", initial, observed, boot_mib=boot_mib)
    if geometry is not None:
        row["boot_model"] = geometry
    return row


def _case(qemu, inputs, dispatch, *, boot_mib=8):
    layout, elf, tree, _, shelf = inputs
    success = dispatch.case == "ready"
    nonce = random.randrange(2, watch.MASK)
    budget = watch.BUDGET_MS["ready" if success else "stalled"]
    options = ("-trace", "enable=arm_psci_call", "-trace", "enable=watchdog_perform_action",
               "-global", f"zero-boot-watch.timeout-ns={budget * 1_000_000}",
               "-global", f"zero-boot-watch.nonce={nonce}", "-action", "watchdog=reset")
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        disk = stock._base(folder, True)
        identity, digest = cold._identity(disk), stock._digest(disk)
        with warm._machine(qemu, folder, disk, layout, elf, tree, shelf,
                           extra=options, dispatch=dispatch) as vm:
            result = _observe(*vm, folder, dispatch, shelf, nonce, boot_mib=boot_mib)
        trace = folder / "trace"
        if not 0 < trace.stat().st_size <= warm_trace.TRACE_LIMIT:
            raise RuntimeError("Missing or oversized loader trace")
        validate = guest_trace.validate if success else watch_trace.validate
        io, boot = validate(trace.read_bytes(), result["frames"])
        if identity != cold._identity(disk) or digest != stock._digest(disk):
            raise RuntimeError("Base changed during loader rehearsal")
        result["stock"].update(boot, base_unchanged=True)
    return dict(**result, io=io, loader_sha256=hashlib.sha256(dispatch.code).hexdigest())


def _trials(qemu):
    stock.layout.audit(stock_report=None, partition_report=None)
    qemu = Path(qemu).resolve(strict=True)
    inputs = cold._reader(boot_watch=True)
    raw = image.pack(inputs)
    loaders = {cfg: _loader(raw[:512], cfg) for cfg in (None, "bad_copy", "cut_copy")}
    cases = {}
    for case in CASES:
        try:
            dispatch = Dispatch(inputs, raw, loaders.get(case, loaders[None]), case)
            cases[case] = _case(qemu, inputs, dispatch)
        except Exception as error:
            error.add_note("RAM loader case " + case)
            raise
    return cases, inputs


def check_result(report, stock_control, reader_sha256):
    if (report["simulation"] != "passed" or report["synthetic"] is not True
            or report["hardware_ready"] is not False or report["host_selected"] is not True
            or report["firmware"] != "5.20.3" or report["profile"] != "sim-boot-watch"
            or report["temporary_boot"] != "unverified" or report["recovery"] != "unverified"
            or report["physical_ownership_verified"] is not False or report["host_resets"] != 0
            or report["verified_backup_bytes"] != 0 or report["user_area_bytes"] != stock.SIZE
            or report["reader_sha256"] != reader_sha256 or not re.fullmatch("[a-f0-9]{64}", reader_sha256)
            or report["loader_entry"] != image.LOADER or report["reader_entry"] != high.ENTRY
            or report["input_start"] != image.BASE or report["input_bytes"] != image.SIZE
            or report["kernel_bytes"] != image.KERNEL_SIZE or report["tree_bytes"] != 86144
            or report["dtb_shortfall"] != 128 or not 0 < report["shelf_bytes"] <= ram_map.SHELF_SIZE
            or set(report["cases"]) != set(CASES)):
        raise RuntimeError("Unexpected loader simulation scope")
    if (stock_control["partitions"] != 10 or not stock_control["dm0_mounted"]
            or stock_control["user_store"] != "mounted" or not stock_control["base_unchanged"]
            or stock_control["overlay_write_partitions"] != [10] or not stock_control["stock_arm32_entry"]):
        raise RuntimeError("Missing formatted Linux control")
    total = image.KERNEL_SIZE + report["tree_bytes"] + report["shelf_bytes"]
    loaders = {k: r["loader_sha256"] for k, r in report["cases"].items()}
    if (len(set(loaders.values())) != 3 or any(not re.fullmatch("[a-f0-9]{64}", d) for d in loaders.values())
            or any(loaders[name] != loaders["ready"] for name in ("header", "kernel", "tree", "shelf"))):
        raise RuntimeError("Invalid loader variant")
    for name, code in CASES.items():
        item = report["cases"][name]
        timer, io, state = item["timer"], item["io"], item["observed"]
        success = name == "ready"
        count = {"ready": total, "bad_copy": total, "cut_copy": image.KERNEL_SIZE // 2}.get(name, 0)
        deadline = 4000 if success else 1000
        if (state["code"] != code or state["copied"] != count or state["mailbox_ready"] is not success
                or state["source_unchanged"] is not True or state["pc"] != (None if success else PARK)
                or state["parked_samples"] != (0 if success else 3) or item["stock"] != stock_control
                or item["guest_resets"] != 1 or item["watchdog_events"] != int(not success)
                or item["frames"] != (14 if success else 0)
                or io["snapshot_setup_writes"] != 2 or io["msdc_mmio"] or io["guest_block_reads"]
                or io["guest_block_writes"] or io["hardware_ready"] is not False
                or (io.get("touch_transfers", 0) <= 2 if success else "touch_transfers" in io)
                or timer["arms"] != 1 or timer["pending_after_reset"] is not False
                or timer["accepted"] != int(success) or timer["expirations"] != int(not success)
                or timer["budget_ms"] != deadline or timer["stock_observed_ns"] <= 0
                or not deadline * 1_000_000 <= timer["decision_elapsed_ns"] <= timer["reset_elapsed_ns"]):
            raise RuntimeError("Incomplete loader trial for " + name)


def _report(cases, inputs):
    layout, elf, tree, _, shelf = inputs
    result = dict(simulation="passed", synthetic=True, hardware_ready=False, host_selected=True,
                  physical_ownership_verified=False, host_resets=0, temporary_boot="unverified",
                  recovery="unverified", verified_backup_bytes=0, user_area_bytes=stock.SIZE,
                  firmware="5.20.3", profile="sim-boot-watch", reader_sha256=hashlib.sha256(elf).hexdigest(),
                  loader_entry=image.LOADER, reader_entry=high.ENTRY, input_start=image.BASE,
                  input_bytes=image.SIZE, kernel_bytes=image.KERNEL_SIZE, tree_bytes=len(tree),
                  shelf_bytes=len(shelf), dtb_shortfall=layout["dtb"]["shortfall"], cases=cases)
    docs = entry_audit.ROOT / "docs"
    control = json.loads((docs / "zero-readiness.json").read_bytes())["stock_geometry"]["ext4"]
    prior = json.loads((docs / "boot-watch.json").read_bytes())
    check_result(result, control, prior["reader_sha256"])
    return result


def run(qemu):
    return _report(*_trials(qemu))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().qemu), indent=2))
