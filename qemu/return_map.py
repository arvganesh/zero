"""Offline AO5 placement checks for an isolated simulated caller and diagnostic.

Linux resource names describe static claims. System RAM can contain live pages
with no individual name, so this cannot establish ownership on a running device.
"""
import re
import struct

from . import ram_map


POOL = (0x45600000, 0x48000000)
SIZE = 0x20000
ALIGNMENT = 0x10000

# Half-open, like the simulator. Linux prints inclusive upper bounds.
_KERNEL = {"Kernel code": (0x40008000, 0x41000000),
           "Kernel data": (0x41100000, 0x41480DF8)}
_ROW = re.compile(r"((?:  ){0,8})([0-9a-fA-F]{8})-([0-9a-fA-F]{8}) : ([!-~][ -~]*)")


def _linux(text, base, end):
    if not isinstance(text, str) or not 0 < len(text) <= 1 << 20:
        raise ValueError("Expected a bounded saved AO5 Linux resource map")
    banks, kernel, ancestors = [], {}, []
    for line in text.removesuffix("\n").split("\n"):
        row = _ROW.fullmatch(line)
        if not row or line.endswith(" ") or " : " in row[4]:
            raise ValueError("Malformed saved AO5 resource row")
        depth = len(row[1]) // 2
        lo, hi, name = int(row[2], 16), int(row[3], 16) + 1, row[4]
        if not 0 < lo < hi or depth > len(ancestors):
            raise ValueError("Invalid AO5 resource bounds or indentation")
        # A depth-first listing must finish the previous sibling (including
        # all its descendants) before starting the next resource at this level.
        if depth < len(ancestors) and lo < ancestors[depth][1]:
            raise ValueError("Ambiguous or out-of-order AO5 resources")
        del ancestors[depth:]
        if depth and (not ram_map._within(ancestors[-1], lo, hi) or ancestors[-1] == (lo, hi)):
            raise ValueError("AO5 child resource outside or duplicating its parent")
        ancestors.append((lo, hi))
        if name == "System RAM":
            if depth:
                raise ValueError("Unexpected nested AO5 System RAM")
            banks.append((lo, hi))
        elif not depth and lo < ram_map.DRAM[1] and ram_map.DRAM[0] < hi:
            raise ValueError("Unexpected top-level AO5 DRAM resource")
        elif lo < end and base < hi:
            raise ValueError("Diagnostic overlaps a named Linux resource")
        if name in _KERNEL:
            if depth != 1 or name in kernel:
                raise ValueError("Ambiguous AO5 kernel resources")
            kernel[name] = (lo, hi)
    if tuple(banks) != ram_map.BANKS or kernel != _KERNEL:
        raise ValueError("Incomplete or different saved AO5 Linux map")
    if not any(ram_map._within(bank, base, end) for bank in banks):
        raise ValueError("Diagnostic outside one AO5 System RAM bank")


def validate(tree: bytes, iomem: str, base: int) -> dict:
    """Admit [base, end) only for the dedicated offline simulator pool."""
    if (type(base) is not int or base % ALIGNMENT
            or not ram_map._within(POOL, base, base + SIZE)):
        raise ValueError("Invalid simulated diagnostic placement")
    end = base + SIZE
    if not isinstance(tree, (bytes, bytearray)) or len(tree) > ram_map.DTB_LIMIT - ram_map.DTB:
        raise ValueError("Expected a bounded AO5 device tree")
    try:
        reserved, _ = ram_map._tree(bytes(tree))
        ram_map._disjoint([*reserved, (ram_map.DTB, ram_map.DTB_LIMIT, "DTB"),
                           (base, end, "diagnostic")])
    except (ValueError, struct.error):
        # The shared parser's diagnostics can contain private DTB node names.
        raise ValueError("Invalid AO5 tree or overlapping reservations") from None
    _linux(iomem, base, end)
    return dict(hardware_ready=False, physical_ownership_verified=False,
                base=base, end=end, size=SIZE, alignment=ALIGNMENT, system_ram=True)
