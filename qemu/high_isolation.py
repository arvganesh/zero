"""Inject stale descriptors in a private test build of the high RAM reader."""
import hashlib
import mmap
from pathlib import Path
import subprocess
import tempfile

from . import fault_record, fault_trial, high_trial, ram_map, ram_shelf, readiness

# Only the private test build reads the selector, in an otherwise idle
# word above the battery gauge in this test's simulated reader stack.
SELECTOR = 0x46400020
CASES = {
    "reader_old_stack": "tables[READER].ram[2] = 0x40400000 | BLOCK | XN | USER_RW",
    "hash_low_last_block": "tables[HASH].ram[23] = 0x42e00000 | BLOCK | XN",
    "panel_old_staging": "tables[PANEL].ram[RAM_INDEX+8] = 0x41000000 | DMA_RAM",
    "input_old_touch": "tables[INPUT].buffer_l3[1] = 0x41a01000 | DMA_RAM | 3",
    "input_low_tail": "tables[INPUT].buffer_l3[510] ^= 0x06000000",
    "reader_shelf_writable": "tables[READER].ram[71] &= !RO",
    "reader_spare_root": "tables[READER].root[3] = tables[READER].root[1]",
    "hash_foreign_table": "k.tasks[HASH].table = k.tasks[INPUT].table",
    "hash_frame_alias": "tables[HASH].buffer_l3[1] ^= 0x06000000",
    "panel_device_alias": "tables[PANEL].device_l3[13] = 0x40200000 | DEVICE_PAGE",
    "input_serial_alias": "tables[INPUT].serial_l3[0] = 0x40100000 | DEVICE_PAGE",
    "input_i2c_alias": "tables[INPUT].input_l3[30] = 0x40000000 | DEVICE_PAGE",
    "reader_retained_storage": "tables[READER].device_l2[0x11200000>>21] = 0x11200000 | (DEVICE_PAGE & !2)",
    "panel_bad_parent": "tables[PANEL].ram[RAM_INDEX+7] = 0x40001003",
    "input_touch_cached": "tables[INPUT].buffer_l3[1] &= !(7<<2)",
    "journal_cached": "tables[READER].buffer_l3[0] &= !(7<<2)",
    "journal_executable": "tables[READER].buffer_l3[7] &= !XN",
    "journal_shelf_alias": "tables[READER].buffer_l3[3] = 0x48000000 | DMA_RAM | 3",
    "journal_overrun": "tables[READER].buffer_l3[8] = 0x49808000 | DMA_RAM | 3",
    "journal_peer": "tables[HASH].ram[76] = tables[READER].ram[76]",
    "journal_block": "tables[READER].ram[76] = 0x49800000 | DMA_RAM",
}


STORE_CASES = {
    "journal_device_missing": "tables[READER].serial_l3[255] = 0",
    "journal_device_read_only": "tables[READER].serial_l3[255] |= RO",
    "journal_device_cached": "tables[READER].serial_l3[255] &= !(7 << 2)",
    "journal_device_executable": "tables[READER].serial_l3[255] &= !XN",
    "journal_device_peer": "tables[INPUT].serial_l3[255] = tables[READER].serial_l3[255]",
    "journal_device_alias": "tables[READER].serial_l3[254] = tables[READER].serial_l3[255]",
    "journal_device_mmc": "tables[READER].serial_l3[255] = 0x11230000 | DEVICE_PAGE | USER_RW",
}


def _inject(build, atlas, profile, scenarios):
    fault_trial._stage(build)
    anchor = "        for (id, table) in tables.iter().enumerate() {"
    cases = "".join(f"            {i} => {code},\n" for i, code in enumerate(scenarios.values(), 1))
    fault_trial._replace(build / "src/bin/scheduler.rs", anchor,
                         f"        match ({SELECTOR:#x} as *const u32).read_volatile() {{\n"
                         + cases + "            _ => (),\n        }\n" + anchor)
    return fault_trial._compile(build, atlas, features=profile)


def _launch(folder, args, index, count):
    trace, ram = folder / "events", folder / "memory"
    with ram.open("x+b") as stream:
        stream.truncate(1 << 30)
        with mmap.mmap(stream.fileno(), 0) as memory:
            seed = high_trial._seed(memory)
            cmd = [*args, "-device", f"loader,addr={SELECTOR:#x},data={index},data-len=4",
                   "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                   + str(ram).replace(",", ",,") + ",share=on",
                   "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
            if index:
                proc = subprocess.run([*cmd, "-nic", "none", "-serial", "stdio", "-display", "none"],
                                      input=b"q", capture_output=True, check=True, timeout=12)
                if proc.stdout or trace.stat().st_size:
                    raise RuntimeError("Invalid high reader table reached a peripheral")
            elif (readiness.boot(cmd, shelf_records=count) != "read, sleep, wake, exit"
                  or readiness.trace_counts(trace)["mmc"]):
                raise RuntimeError("High reader isolation control failed")
            if high_trial._digest(memory, high_trial.RAM, high_trial.LOW_END) != seed:
                raise RuntimeError("Low RAM changed during the table check")
            slot = high_trial.FAULT
            result = fault_record.decode(memory[slot:slot+fault_record.SIZE])
            if index:
                if not result or result["task"] != "kernel" or result["code"] != 10:
                    raise RuntimeError("Missing table validation fault")
                return result["code"]
            if result is not None:
                raise RuntimeError("Unexpected control fault")


def run(qemu, tree, iomem, shelf, work, *, store=False):
    import amaro
    atlas, _ = amaro.room.fonts(amaro.OUT)
    profile = "sim-journal" if store else "high-ram"
    scenarios = CASES | STORE_CASES if store else CASES
    normal = amaro.compile_micro(profile, atlas=atlas, offline=True)
    ram_map.validate(tree, normal, len(shelf), iomem=iomem, high=True, store=store)
    count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    # Cargo merges parent .cargo/config.toml files. A nested source copy
    # would pass -Tkernel.ld twice and corrupt the BSS program header.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory(dir=work) as guest:
        root = Path(tmp).absolute()
        kernel = _inject(root, atlas, profile, scenarios)
        diagnostic = kernel.read_bytes()
        if normal == diagnostic:
            raise RuntimeError("Missing high reader diagnostic")
        ram_map.validate(tree, diagnostic, len(shelf), iomem=iomem, high=True, store=store)
        folder = Path(guest).absolute()
        args = [qemu, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-no-reboot", "-kernel", high_trial._stub(folder),
                *ram_shelf._loader(kernel)]
        for name, data, addr in (("tree", tree, ram_map.DTB), ("shelf", shelf, ram_map.SHELF_START)):
            path = folder / name
            path.write_bytes(data)
            args += ram_shelf._loader(path, addr)
        rejected = {}
        for i, key in enumerate(["control", *scenarios]):
            with tempfile.TemporaryDirectory(dir=folder) as attempt:
                code = _launch(Path(attempt), args, i, count)
                if i:
                    rejected[key] = code
        if kernel.read_bytes() != diagnostic:
            raise RuntimeError("High reader test build changed")
    return dict(simulation="passed", hardware_ready=False, control="read, sleep, wake, exit",
                rejected=rejected, rejected_mmio_events=0, first_bank_unchanged=True,
                reader_sha256=hashlib.sha256(normal).hexdigest(),
                diagnostic_sha256=hashlib.sha256(diagnostic).hexdigest())
