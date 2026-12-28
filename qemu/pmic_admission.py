"""Check the virtual power guest's own route validation before peripheral access."""
from pathlib import Path
import struct
import tempfile

from . import handoff_trial, native_image, pmic_map, ram_map, ram_shelf


def cases(tree):
    """Alter one property at a time, without changing structure or tree size."""
    pmic_map.validate(tree)
    offsets = {}
    nodes = ram_map._nodes(tree, offsets=offsets)
    bus, chip = pmic_map.I2C, pmic_map.PMIC
    for label, path, key, offset, change in (
            ("bus_alias", "/aliases", "i2c1", 9, b"e"),
            ("controller", bus, "reg", 4, 0x1001e000),
            ("dma", bus, "reg", 20, 0x11000180),
            ("frequency", bus, "clock-frequency", 0, 400000),
            ("clock", bus, "clocks", 4, 41),
            ("bus_irq", bus, "interrupts", 4, 117),
            ("primary_address", chip, "reg", 0, 0x4d),
            ("primary_model", chip, "compatible", 11, b"7"),
            ("pmic_irq", chip, "interrupts", 0, 61),
            ("irq_parent", chip, "interrupt-parent", 0, 1),
            ("secondary_address", pmic_map.SECONDARY, "reg", 0, 0x4b),
            ("secondary_disabled", pmic_map.SECONDARY, "status", 0, b"fail")):
        change = struct.pack(">I", change) if isinstance(change, int) else change
        field = nodes[path][key]
        old = field[offset:offset+len(change)]
        if len(old) != len(change) or old == change:
            raise ValueError("Invalid virtual PMIC test case")
        at = offsets[path, key] + offset
        data = tree[:at] + change + tree[at+len(change):]
        try:
            pmic_map.validate(data)
        except ValueError:
            yield label, data
        else:
            raise RuntimeError("Host accepted inconsistent virtual power routing")


def run(folder, kernel):
    import amaro
    tree = (folder / "tree.dtb").read_bytes()
    info = native_image.audit(kernel, ram_shelf=True, bellatrix=True, power=True)
    rejected = {}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        image = root / "power.elf"
        image.write_bytes(kernel)
        # Use the same guest as the successful Bellatrix4 run. The amaro32
        # monitor must see a diagnostic stop before this guest can touch IO.
        for label, altered in cases(tree):
            path = root / (label + ".dtb")
            path.write_bytes(altered)
            args = [amaro.QEMU, "-machine", "amaro32", "-accel", "tcg", "-nodefaults",
                    "-no-reboot", "-kernel", str(amaro.OUT / "entry32"),
                    *ram_shelf._loader(image), *ram_shelf._loader(path, ram_map.DTB)]
            handoff_trial.observe(args, 7, info["segments"][-1])
            rejected[label] = 7
    return dict(reader_sha256=info["sha256"], rejected=rejected, mmio_events=0,
                writable_image_unchanged=True, hardware_ready=False)
