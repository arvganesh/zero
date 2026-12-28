"""Challenge the real diskless Zero reader before its first peripheral access."""
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time

from . import entry_audit, irq_map, irq_trial, native_image, ram_map, ram_shelf
from . import display_map as dm

ZERR = 0x5A455252
STACK_TOP = 0x40400000
CANARY = 0xD51EAC37


def cases(tree):
    """Only edit disposable bytes. Keep offsets, lengths and DTB slack intact."""
    ram_map._tree(tree)
    yield "bad_magic", 6, bytes(4) + tree[4:]
    header = struct.unpack_from(">I", tree, 16)[0]
    for i, (address, size) in enumerate(ram_map.reservations(tree)):
        if address in (ram_map.DTB, ram_map.DTB_LIMIT):
            raw = bytearray(tree)
            struct.pack_into(">Q", raw, header + 16*i + 8, size - 1 if address != ram_map.DTB else 40)
            yield ("short_self" if address == ram_map.DTB else "short_initrd"), 7, bytes(raw)
    for label, old, new in [
        ("missing_chosen_start", b"linux,initrd-start\0", b"linux,initrd-stArt\0"),
        ("missing_static_range", b"ramoops@44410000\0", b"ramoops@44410001\0"),
        ("no_map_removed", b"no-map\0", b"no-maX\0"),
        ("wrong_extent", struct.pack(">QQ", 0x44410000, 0xe0000),
         struct.pack(">QQ", 0x44410000, 0xd0000)),
    ]:
        if len(old) != len(new) or tree.count(old) != 1:
            raise ValueError(f"Ambiguous AO5 test mutation {label}")
        yield label, 7, tree.replace(old, new)


def _dma_edges(tree):
    """Resolve the eight edges shared by the synthetic and captured graphs."""
    offsets = {}
    route = dm._Route(ram_map._nodes(tree, offsets=offsets))
    ref = route.refs
    # One replacement cell per case. Redirect references to other real
    # providers rather than relying on invalid or missing phandle numbers.
    edges = (
        ("hwt_port", dm.HWT, "iommus", route.indexed(dm.M4U, dm.PORTS), 19, ref(9)),
        ("hwt_larb", dm.HWT, "mediatek,larb", ref(dm.LARB0), 0, ref(dm.LARB1)),
        ("pipeline_owner", dm.HWT, "memory-region", ref(dm.PIPE), 0, ref(dm.SMI)),
        ("m4u_cells", dm.M4U, "#iommu-cells", ref(1), 0, ref(2)),
        ("m4u_larbs", dm.M4U, "mediatek,larbs", ref(dm.LARB0, dm.LARB1), 0, ref(dm.LARB1)),
        ("larb_smi", dm.LARB1, "mediatek,smi", ref(dm.SMI), 0, ref(dm.LARB0)),
        ("rdma_provider", dm.RDMA, "iommus", ref(dm.M4U, 32), 0, ref(dm.SMI)),
        ("wrot_port", dm.WROT, "iommus", ref(dm.M4U, 33), 1, ref(32)),
    )
    targets = []
    for label, path, key, expected, index, replacement in edges:
        route.check(path, **{key: expected})
        pos = offsets[path, key] + index * 4
        if index * 4 + 4 > len(expected) or tree[pos:pos + 4] == replacement:
            raise ValueError("Invalid DMA handoff test target")
        targets.append((label, pos, replacement))
    return targets


def dma_cases(tree):
    """Preserve both earlier admission checks, including all provider identities."""
    tree = bytes(tree)
    ram_map._tree(tree)
    irq_map.validate(tree)
    for label, pos, replacement in _dma_edges(tree):
        altered = tree[:pos] + replacement + tree[pos + 4:]
        ram_map._tree(altered)
        irq_map.validate(altered)
        yield label, 7, altered


def verify_stop(text, expected, *, high=False):
    top = STACK_TOP + (native_image.HIGH_OFFSET if high else 0)
    regs = {k: int(v, 16) for k, v in re.findall(r"(R\d\d)=([0-9a-fA-F]+)", text)}
    if (regs.get("R12") != ZERR or regs.get("R00") != expected or regs.get("R08") != expected
            or regs.get("R13") != (0 if expected <= 6 else top)):
        raise RuntimeError("Wrong Zero handoff rejection or stack pointer")


def observe(args, expected, bss=None, *, high=False):
    """Require a positive stop marker. A crash, silent hang or reset is a failure."""
    if "-kernel" not in args or any(flag in args for flag in ("-bios", "-drive", "-blockdev")):
        raise ValueError("Direct QEMU handoff only")
    shift = native_image.HIGH_OFFSET if high else 0
    writable, fault = native_image.DATA + shift, native_image.FAULT_AREA + shift
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        trace = folder / "trace"
        cmd = [*args, "-S", "-display", "none", "-serial", "null", "-nic", "none",
               "-qmp", "stdio", "-trace", "enable=memory_region_ops_*,file=" + str(trace).replace(",", ",,")]
        if bss:
            cmd += ["-device", f"loader,addr={bss['start']:#x},data={CANARY:#x},data-len=4",
                    "-device", f"loader,addr={fault:#x},data={CANARY:#x},data-len=4"]

        def snapshot(name):
            path = folder / name
            count = native_image.STACK - native_image.DATA
            monitor.command("pmemsave", val=writable, size=count, filename=str(path))
            data = path.read_bytes()
            if len(data) != count:
                raise RuntimeError("Incomplete writable memory snapshot")
            return data

        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as vm:
            try:
                monitor = entry_audit.Monitor(vm)
                if monitor.command("query-block"):
                    raise RuntimeError("Handoff test unexpectedly has a disk")
                if bss:
                    before = snapshot("before")
                    for location in (bss["start"], fault):
                        if struct.unpack_from("<I", before, location - writable)[0] != CANARY:
                            raise RuntimeError("Missing kernel canary before execution")
                monitor.command("cont")
                while f"r12={ZERR:08x}" not in monitor.regs().lower():
                    if trace.exists() and trace.stat().st_size > 4096:
                        raise RuntimeError("Guest continued into device initialization")
                    time.sleep(.01)
                monitor.command("stop")
                verify_stop(monitor.regs(), expected, high=high)
                if bss and snapshot("after") != before:
                    raise RuntimeError("Rejected reader changed writable image memory")
                if monitor.resets:
                    raise RuntimeError("Unexpected reset during handoff")
                monitor.command("quit")
                if vm.wait(timeout=2):
                    raise RuntimeError("QEMU did not exit cleanly")
            finally:
                if vm.poll() is None:
                    vm.kill()
                    vm.wait(timeout=2)
        if trace.stat().st_size:
            raise RuntimeError("Unexpected MMIO on rejected handoff")


def run(folder, args):
    """Use the same immutable ELF and shelf as the successful diskless trial."""
    root = folder.absolute()
    elf = root / "reader.elf"
    dtb = root / "tree.dtb"
    tree = dtb.read_bytes()
    image = native_image.audit_file(elf, ram_shelf=True)
    pos = args.index(ram_shelf._loader(dtb, ram_map.DTB)[1])
    if args[pos-3:pos+3] != (ram_shelf._loader(elf) + ram_shelf._loader(dtb, ram_map.DTB)
                             + ram_shelf._loader(root / "shelf.bin", ram_map.SHELF_START)):
        raise ValueError("Handoff test requires the original diskless loaders")
    irq_map.validate(tree)
    rejected = {}
    routes, cpu, dma = {}, {}, {}
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        entry = args.index("-kernel") + 1
        for label, (expected, setup) in entry_audit.CPU_FAULTS.items():
            workspace = Path(tmp) / label
            workspace.mkdir()
            command = list(args)
            command[entry] = str(entry_audit.make_stub(workspace, setup))
            observe(command, expected, image["segments"][-1])
            cpu[label] = expected
        for challenges, check, results in ((cases, ram_map._tree, rejected),
                                            (irq_trial.cases, irq_map.validate, routes),
                                            (dma_cases, _dma_edges, dma)):
            for label, expected, altered in challenges(tree):
                try:
                    check(altered)
                except ValueError:
                    pass
                else:
                    raise RuntimeError(f"Host accepted invalid handoff {label}")
                path = Path(tmp) / (label + ".dtb")
                path.write_bytes(altered)
                command = args[:pos-1] + ram_shelf._loader(path, ram_map.DTB) + args[pos+1:]
                observe(command, expected, image["segments"][-1])
                results[label] = expected
    if len(routes) != 9 or len(rejected) != 7 or len(dma) != 8:
        raise RuntimeError("Incomplete handoff trials")
    return dict(reader_sha256=image["sha256"], rejected=rejected, routes_rejected=routes,
                cpu_rejected=cpu, dma_rejected=dma, mmio_events=0,
                writable_image_unchanged=True, hardware_ready=False)
