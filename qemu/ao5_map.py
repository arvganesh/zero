"""Export AO5 physical reg ranges. Ignore child buses without identity ranges."""
import argparse
import csv
import hashlib
from pathlib import Path
import subprocess
import tempfile

from inspect_ao5 import cells, get, reservations


def nodes(tree):
    text = subprocess.check_output(["dtc", "-q", "-I", "dtb", "-O", "dts", tree], text=True)
    stack = []
    result = {}
    for line in text.splitlines():
        line = line.strip()
        if line.endswith(" {"):
            stack.append(line[:-2].strip("/"))
            path = "/".join(stack) or "/"
            result[path] = {}
        elif line == "};":
            stack.pop()
        elif stack and line.endswith(";"):
            key, _, value = line[:-1].partition(" = ")
            result["/".join(stack) or "/"][key] = value
    return result


def ints(value):
    if not (value.startswith("<") and value.endswith(">")):
        raise ValueError(value)
    return [int(v, 0) for v in value[1:-1].split()]


def rows(tree):
    data = nodes(tree)
    identity = {"/"}
    for path, props in data.items():
        if path == "/":
            continue
        parent = path.rsplit("/", 1)[0] or "/"
        if parent not in identity:
            continue
        if props.get("ranges") == "":
            identity.add(path)
        if "reg" not in props:
            continue
        bus = data[parent]
        if any(ints(bus[k]) != [2] for k in ("#address-cells", "#size-cells")):
            raise ValueError(f"Unexpected address format at {parent}")
        reg = ints(props["reg"])
        irq = props.get("interrupts", "")
        if irq:
            irq = " ".join(hex(v) for v in ints(irq))
        names = props.get("reg-names", "").strip('"').split('", "')
        for i, (hi, lo, shi, slo) in enumerate(zip(*[iter(reg)] * 4, strict=True)):
            base, size = hi << 32 | lo, shi << 32 | slo
            kind = "reserved" if parent == "/reserved-memory" else "mmio"
            if props.get("device_type") == '"memory"':
                kind = "dram"
            model = {0x11002000: "8250 subset", 0xc000000: "GICv3 distributor",
                     0xc080000: "GICv3 redistributors"}.get(base, "absent")
            if path == "/hwtcon_v2@14000000" and base == 0x14000000:
                model = "ARM32 pipeline subset"
            if path == "/mmc@11230000" and base == 0x11230000:
                model = "ARM32 MSDC read-only PIO"
            if path == "/i2c@1001e000":
                model = "ARM32 I2C2 combined reads" if i == 0 else "ARM32 I2C2 DMA"
            if path == "/pinctrl@1000b000":
                model = "ARM32 EINT15"
            if kind == "dram":
                model = "four Linux-visible banks"
            if kind == "reserved":
                model = "reserved in mapped RAM"
                if "no-map" in props:
                    model = "unmapped" if base != 0x44600000 else "unmapped through 0x455fffff"
            yield (f"0x{base:08x}", f"0x{base+size:08x}", f"0x{size:x}", kind, path,
                   i, names[i] if i < len(names) else "", props.get("status", '"okay"').strip('"'),
                   irq, model)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path)
    parser.add_argument("--fit", type=Path, default=Path("target/firmware/extracted/boot_images/boot.img"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tree = args.live
        if not tree:
            conf = "/configurations/" + get(args.fit, "/configurations", "default")
            dt = "/images/" + get(args.fit, conf, "fdt")
            tree = Path(d) / "stock.dtb"
            tree.write_bytes(bytes(cells(args.fit, dt, "data")))
        entries = list(rows(tree))
        for i, (base, size) in enumerate(reservations(tree.read_bytes())):
            model = "mapped RAM, reserved"
            if base == 0x44000000:
                model = "DTB window kept through 0x4407ffff"
            elif base == 0x44080000:
                model = "stock initrd range unused in QEMU"
            entries.append((f"0x{base:08x}", f"0x{base+size:08x}", f"0x{size:x}",
                            "header-reserved", "/memreserve/", i, "", "", "", model))
        entries.sort(key=lambda r: int(r[0], 16))
        print(get(tree, "/", "model"), hashlib.sha256(tree.read_bytes()).hexdigest())
        print(len(entries), "physical ranges")
        with args.out.open("w", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow("start end_exclusive size kind node index name status node_irq_cells qemu".split())
            writer.writerows(entries)


if __name__ == "__main__":
    main()
