"""Prove the cable reader rejects inconsistent AO5 I²C0 routes before MMIO."""
from pathlib import Path
import struct
import tempfile

from . import connector_map, entry_audit, handoff_trial, native_image, ram_map, ram_shelf, usb_map
from .display_map import _Route


def _check(tree):
    # Reuse the independent graph validator without needing a stock event
    # log. None of these checks can establish live pin ownership.
    usb_map.validate(tree)
    route = _Route(ram_map._nodes(tree))
    connector_map._route(route)
    connector_map._conflicts(route)


def cases(tree):
    """One field per case, unchanged property and total lengths."""
    _check(tree)
    offsets = {}
    nodes = ram_map._nodes(tree, offsets=offsets)
    bus, chip = connector_map.BUS, connector_map.DET
    for label, path, key, offset, change in (
            ("alias", "/aliases", "i2c0", 8, b"9"),
            ("bus", bus, "reg", 4, 0x10019000),
            ("dma", bus, "reg", 20, 0x11000100),
            ("frequency", bus, "clock-frequency", 0, 1000000),
            ("bus_irq", bus, "interrupts", 4, 127),
            ("bus_clock", bus, "clocks", 4, 42),
            ("parent_clock", bus, "assigned-clock-parents", 4, 47),
            ("wire", bus, "pinctrl-0", 0, 0),
            ("wire_mux", connector_map.BUS_PINS + "/pins_bus", "pinmux", 4, 0x4100),
            ("slave", chip, "reg", 0, 0x26),
            ("model", chip, "compatible", 13, b"3"),
            ("disabled", chip, "status", 0, b"fail"),
            ("interrupt_parent", chip, "interrupt-parent", 0, 0),
            ("interrupt_gpio", chip, "chg_det_int", 4, 42),
            ("interrupt_polarity", chip, "chg_det_int", 8, 0),
            ("ceb", chip, "chg_det_ceb", 4, 31),
            ("sbu", chip, "sbu_mos_en", 8, 1),
            ("interrupt_mux", connector_map.PROFILE + "/pins_usbdet_int", "pinmux", 0, 0x2b01),
            ("shared_vbus", usb_map.EXTCON, "vbus-gpios", 4, 31),
            ("sibling_address", bus + "/fp9967@26", "reg", 0, 0x35),
            ("controller_overlap", "/keypad@10010000", "reg", 4, 0x11006fff),
            ("dma_overlap", "/keypad@10010000", "reg", 4, 0x10fff0f0)):
        change = struct.pack(">I", change) if isinstance(change, int) else change
        field = nodes[path][key]
        old = field[offset:offset+len(change)]
        if len(old) != len(change) or old == change:
            raise ValueError("Invalid connector admission mutation")
        pos = offsets[path, key] + offset
        altered = tree[:pos] + change + tree[pos+len(change):]
        try:
            _check(altered)
        except ValueError:
            yield label, altered
        else:
            raise RuntimeError("Host accepted a contradictory AO5 connector route")


def run(folder, kernel):
    """Use the exact ELF and tree from usb_books.prepare, with no storage attached."""
    import amaro
    info = native_image.audit(kernel, ram_shelf=True, bellatrix=True, power=True, usb=True, cable=True)
    tree = (folder / "tree.dtb").read_bytes()
    rejected = {}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        image, stub = root / "cable.elf", root / "entry.elf"
        image.write_bytes(kernel)
        entry_audit.compile_arm(Path(__file__).with_name("entry32.rs"), stub,
                                Path(__file__).with_name("entry32.ld"), "aarch64-unknown-none")
        for label, altered in cases(tree):
            path = root / (label + ".dtb")
            path.write_bytes(altered)
            args = [amaro.QEMU, "-machine", "amaro32", "-accel", "tcg", "-nodefaults",
                    "-no-reboot", "-kernel", stub,
                    *ram_shelf._loader(image), *ram_shelf._loader(path, ram_map.DTB)]
            handoff_trial.observe(args, 7, info["segments"][-1])
            rejected[label] = 7
    return dict(reader_sha256=info["sha256"], rejected=rejected, mmio_events=0,
                writable_image_unchanged=True, hardware_ready=False)
