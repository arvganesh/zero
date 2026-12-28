"""Single-property AO5 routing faults for the diskless QEMU handoff rehearsal."""
from . import irq_map, ram_map
from .irq_map import GIC, PINS, SYSIRQ, _cells

# Label, absolute FDT path (empty for root), property and new value.
_EDITS = (
    ("timer_ppi", "/timer", "interrupts", _cells(1, 13, 0xf08, 1, 14, 0xf08,
                                                1, 12, 0xf08, 1, 10, 0xf08)),
    ("timer_parent", "/timer", "interrupt-parent", _cells(1)),
    ("gic_cells", GIC, "#interrupt-cells", _cells(2)),
    ("sysirq_parent", SYSIRQ, "interrupt-parent", _cells(1)),
    ("sysirq_compatible", SYSIRQ, "compatible", b"mediatek,mt8513-sysirq\0mediatek,mt6577-sysirq\0"),
    ("cpu0_compatible", "/cpus/cpu@0", "compatible", b"arm,cortex-a57\0"),
    ("pinctrl_cells", PINS, "#interrupt-cells", _cells(3)),
    ("root_parent", "", "interrupt-parent", _cells(4)),
    ("psci_method", "/psci", "method", b"hvc\0"),
)


def cases(tree):
    """Check the clean baseline first. Preserve all padding, slack and other fields."""
    irq_map.validate(tree)
    tree = bytes(tree)
    ram_map._tree(tree)
    offsets = {}
    nodes = ram_map._nodes(tree, offsets=offsets)
    for label, path, key, replacement in _EDITS:
        original = nodes.get(path, {}).get(key)
        if original is None or original == replacement or len(original) != len(replacement):
            raise ValueError(f"Unexpected AO5 baseline for {label}")
        pos = offsets[path, key]
        yield label, 7, tree[:pos] + replacement + tree[pos + len(original):]
