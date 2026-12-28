"""Exercise the ARM32 DMA startup checks in disposable diskless QEMU guests."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from . import fault_record, fault_trial, ram_map, ram_shelf

# The selector and mutations exist only in a temporary source copy. The
# real guard uses CPU address translations, independent of this table code.
CASES = ("cached_panel", "aliased_panel", "cached_touch", "aliased_touch",
         "read_only_touch", "exposed_telemetry", "missing_guard", "uncached_state",
         "reader_maps_input", "panel_writable_frames")
INJECT = """
        match (0x41e0_0000 as *const u32).read_volatile() {
            1 => tables[PANEL].ram[8] &= !(7 << 2),
            2 => tables[PANEL].ram[9] ^= 1 << 21,
            3 => tables[INPUT].buffer_l3[1] &= !(7 << 2),
            4 => tables[INPUT].buffer_l3[1] ^= 1 << 12,
            5 => tables[INPUT].buffer_l3[1] |= RO,
            6 => tables[INPUT].buffer_l3[2] = 0x41a0_2000 | DMA_RAM | 3,
            7 => tables[INPUT].buffer_l3[3] = 0x41a0_3000 | DMA_RAM | 3,
            8 => tables[INPUT].buffer_l3[0] = 0x41a0_0000 | DMA_RAM | 3,
            9 => tables[READER].ram[13] = tables[INPUT].ram[13],
            10 => tables[PANEL].ram[4] &= !RO,
            _ => (),
        }
"""


def _gic_only(trace):
    # The startup IRQ self-test runs before the MMU. Require its actual
    # distributor and redistributor activity, and no peripheral activity.
    seen = set()
    for row in trace.splitlines():
        match = re.match(rb"memory_region_ops_(read|write) cpu 0 .*?addr 0x([0-9a-fA-F]+) ", row)
        if not match:
            raise RuntimeError("Malformed startup MMIO trace")
        addr = int(match[2], 16)
        if not (0x0c000000 <= addr < 0x0c040000 or 0x0c080000 <= addr < 0x0c280000):
            raise RuntimeError("Peripheral access after invalid DMA mapping")
        seen.add((match[1], addr))
    if not {(b"write", 0x0c000000), (b"read", 0x0c080014)} <= seen:
        raise RuntimeError("Missing startup IRQ trace")


def _trial(args, count, index):
    from .readiness import boot, trace_counts
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ram, trace = root / "ram", root / "mmio"
        with ram.open("xb") as stream:
            stream.truncate(1 << 30)
        cmd = [*args, "-device", f"loader,addr=0x41e00000,data={index},data-len=4",
               "-object", "memory-backend-file,id=memory,size=1G,mem-path="
               + str(ram).replace(",", ",,") + ",share=on",
               "-machine", "memory-backend=memory",
               "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
        if not index:
            with fault_record.watch(ram):
                outcome = boot(cmd, shelf_records=count)
            if outcome != "read, sleep, wake, exit" or trace_counts(trace)["mmc"]:
                raise RuntimeError("Failed DMA positive control")
            return outcome
        proc = subprocess.run([*cmd, "-display", "none", "-serial", "stdio", "-nic", "none"],
                              input=b"q", capture_output=True, check=True, timeout=10)
        with ram.open("rb") as stream:
            stream.seek(fault_record.OFFSET)
            record = fault_record.decode(stream.read(fault_record.SIZE))
        if (proc.stdout or not record or record["task"] != "kernel" or record["code"] != 8
                or trace.stat().st_size > 16384):
            raise RuntimeError("Invalid mapping did not stop at the ARM32 translation checks")
        _gic_only(trace.read_bytes())
        return record["code"]


def run(folder, args, atlas):
    if "-kernel" not in args or any(x in args for x in ("-bios", "-drive", "-blockdev", "-sd")):
        raise ValueError("DMA trial requires the diskless ARM32 guest")
    reader = folder.absolute() / "reader.elf"
    loader = ram_shelf._loader(reader)[1]
    if args.count(loader) != 1:
        raise ValueError("Missing unique diskless reader")
    raw, tree = reader.read_bytes(), (folder / "tree.dtb").read_bytes()
    size = (folder / "shelf.bin").stat().st_size
    ram_map.validate(tree, raw, size)
    count = (size - ram_shelf.HEADER) // ram_shelf.PAGE
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp)
        fault_trial._stage(build)
        anchor = '        asm!("b enter",'
        fault_trial._replace(build / "src/bin/scheduler.rs", anchor, INJECT + anchor)
        test = fault_trial._compile(build, atlas)
        image = test.read_bytes()
        ram_map.validate(tree, image, size)
        if raw == image:
            raise RuntimeError("Missing fault injection build")
        diagnostic = list(args)
        diagnostic[diagnostic.index(loader)] = ram_shelf._loader(test)[1]
        control = _trial(diagnostic, count, 0)
        rejected = {case: _trial(diagnostic, count, i) for i, case in enumerate(CASES, 1)}
        if test.read_bytes() != image or reader.read_bytes() != raw:
            raise RuntimeError("DMA guard artifacts changed during test")
    return dict(simulation="passed", hardware_ready=False, control=control, rejected=rejected,
                rejected_non_gic_mmio=0, reader_sha256=hashlib.sha256(raw).hexdigest(),
                diagnostic_sha256=hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    import amaro
    amaro.OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        folder = Path(tmp)
        args = amaro.reading_room(folder, amaro.LIVE_DTB, amaro.DEMO_SHELF, ram_shelf=True)
        print(json.dumps(run(folder, args, amaro.OUT / "room.atlas"), indent=2))
