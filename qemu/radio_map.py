"""Check recorded PW7 radio resources offline. Never maps hardware."""
import csv
import json
from pathlib import Path

from .ram_map import BANKS, STATIC

BT = "/btif@1100c000"
WIFI = "/wifi@18000000"
SHARED = "/consys@18002000"
RESERVED = "/reserved-memory/consys-reserve-memory"
SDIO = "/sdio@11240000"
# Resource order is the reg index, not ascending address order.
WINDOWS = {
    BT: ((0x1100C000, 4096), (0x11000480, 128), (0x11000500, 128)),
    WIFI: ((0x18000000, 0x100000),),
    SHARED: ((0x18002000, 4096), (0x10007000, 256), (0x10001000, 4096),
             (0x10006000, 4096), (0x18007000, 4096), (0x180B1000, 4096),
             (0x180A3000, 4096), (0x180A5000, 2048), (0x180C1000, 4096),
             (0x18004000, 4096)),
    SDIO: ((0x11240000, 4096), (0x11C90000, 4096)),
    RESERVED: ((0x5F000000, 0x400000),),
}
# GIC SPI numbers from the device tree, not Linux virtual IRQs.
SPIS = {BT: (39, 35, 36), WIFI: (132,), SHARED: (131, 133, 134), SDIO: (21,)}


def capture(name):
    with Path(__file__).with_name(f"ao5-{name}.csv").open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames
        if not fields or len(fields) != len(set(fields)):
            raise ValueError("Missing or duplicate AO5 column names")
        rows = list(reader)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("Malformed AO5 resource row")
    return rows


def check(rows, banks=BANKS):
    pending = {(node, i) for node, windows in WINDOWS.items() for i in range(len(windows))}
    for row in rows:
        node = row["node"]
        if node not in WINDOWS:
            continue
        key = node, int(row["index"])
        if key not in pending:
            raise ValueError(f"Duplicate or extra resource {key}")
        pending.remove(key)
        base, size = WINDOWS[node][key[1]]
        cells = tuple(int(v, 0) for v in row["node_irq_cells"].split())
        irq = tuple(x for spi in SPIS.get(node, ()) for x in (0, spi, 1 if spi == 134 else 8))
        if (tuple(int(row[k], 0) for k in ("start", "size", "end_exclusive")) !=
                (base, size, base + size) or cells != irq or
                row["kind"] != ("reserved" if node == RESERVED else "mmio") or
                row["status"] != ("disabled" if node == SDIO else "okay")):
            raise ValueError(f"Resource mismatch {key}")
    if pending:
        raise ValueError(f"Missing resources {sorted(pending)}")
    start, size = WINDOWS[RESERVED][0]
    if (STATIC["consys-reserve-memory"] != (start, start + size) or
            any(lo < start + size and hi > start for lo, hi in banks)):
        raise ValueError("Connectivity reservation conflicts with guest RAM")
    return {"btif": {"controller": WINDOWS[BT][0][0], "tx_dma": WINDOWS[BT][1][0],
                     "rx_dma": WINDOWS[BT][2][0]}, "wifi": WINDOWS[WIFI][0][0],
            "shared_windows": len(WINDOWS[SHARED]), "reserved_bytes": size,
            "sdio_enabled": False, "hardware_tested": False}


def saved_inventory():
    """Report only the two bundled CSVs, independently of any user-supplied DTB."""
    sources, profile = {}, None
    for name in ("stock", "live"):
        try:
            profile = check(capture(name))
        except OSError:
            sources[name] = "unavailable"
        except (ValueError, KeyError, csv.Error):
            sources[name] = "invalid"
        else:
            sources[name] = "matched"
    matched = all(status == "matched" for status in sources.values())
    return {"csv": sources, "profile": profile if matched else None, "hardware_ready": False}


if __name__ == "__main__":
    print(json.dumps({name: check(capture(name)) for name in ("stock", "live")}, indent=2))
