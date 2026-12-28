"""Check the fixed AO5 CPU and interrupt routes using a supplied DTB only."""
import struct


GIC = "/interrupt-controller@0c000000"
SYSIRQ = "/interrupt-controller@10200a80"
PINS = "/pinctrl@1000b000"
I2C = "/i2c@1001e000"
TOUCH = I2C + "/focaltech@38"
UART = "/serial@11002000"
MMC = "/mmc@11230000"
SIMULATED_MMC = b"mediatek,mt8518-mmc\0mediatek,mt8516-mmc\0"
HWT = "/hwtcon_v2@14000000"
CPUS = ("/cpus/cpu@0", "/cpus/cpu@1")


def _cells(*values):
    return struct.pack(f">{len(values)}I", *values)


def _controller(handle, cells):
    return {"phandle": _cells(handle), "#interrupt-cells": _cells(cells),
            "interrupt-controller": b""}


# These are the actual cells and compatible lists used by this board profile.
# The GIC and timer have direct parents. Ordinary SPIs inherit the system
# interrupt controller from the root, and touch uses the pin controller.
_EXPECTED = {
    "": {"compatible": b"mediatek,mt8110\0mediatek,mt8512\0",
         "#address-cells": _cells(2), "#size-cells": _cells(2), "interrupt-parent": _cells(1)},
    GIC: {**_controller(4, 3), "compatible": b"arm,gic-v3\0", "interrupt-parent": _cells(4),
          "reg": _cells(0, 0x0c000000, 0, 0x40000, 0, 0x0c080000, 0, 0x200000),
          "interrupts": _cells(1, 9, 0xf04)},
    SYSIRQ: {**_controller(1, 3), "compatible": b"mediatek,mt8512-sysirq\0mediatek,mt6577-sysirq\0",
             "interrupt-parent": _cells(4), "reg": _cells(0, 0x10200a80, 0, 0x50)},
    "/timer": {"compatible": b"arm,armv8-timer\0", "interrupt-parent": _cells(4),
               "interrupts": _cells(1, 13, 0xf08, 1, 14, 0xf08, 1, 11, 0xf08, 1, 10, 0xf08),
               "clock-frequency": _cells(13_000_000)},
    PINS: {**_controller(22, 2), "compatible": b"mediatek,mt8512-pinctrl\0mediatek,mt8113-pinctrl\0",
           "reg": _cells(0, 0x1000b000, 0, 0x1000), "interrupts": _cells(0, 86, 4)},
    I2C: {"compatible": b"mediatek,mt8512-i2c\0", "#address-cells": _cells(1), "#size-cells": _cells(0),
          "reg": _cells(0, 0x1001e000, 0, 0x100, 0, 0x11000180, 0, 0x80), "interrupts": _cells(0, 117, 8)},
    TOUCH: {"compatible": b"focaltech,fts\0", "reg": _cells(0x38),
            "interrupt-parent": _cells(22), "interrupts": _cells(15, 2)},
    UART: {"compatible": b"mediatek,mt8512-uart\0mediatek,mt6577-uart\0",
           "reg": _cells(0, 0x11002000, 0, 0x1000), "interrupts": _cells(0, 24, 8)},
    MMC: {"compatible": b"falcon_blk\0", "interrupts": _cells(0, 20, 8),
          "reg": _cells(0, 0x11230000, 0, 0x1000, 0, 0x11cd0000, 0, 0x1000)},
    HWT: {"compatible": b"mediatek,hwtcon_v2\0", "reg": _cells(0, 0x14000000, 0, 0x10000,
                                                               0, 0x15000000, 0, 0x10000),
          "interrupts": _cells(0, 172, 8, 0, 184, 8, 0, 183, 8, 0, 195, 8,
                               0, 197, 8, 0, 179, 8, 0, 180, 8)},
    "/psci": {"compatible": b"arm,psci-0.2\0", "method": b"smc\0"},
    "/cpus": {"#address-cells": _cells(1), "#size-cells": _cells(0)},
    **{path: {"reg": _cells(i), "compatible": b"arm,cortex-a53\0", "device_type": b"cpu\0",
              "enable-method": b"psci\0"} for i, path in enumerate(CPUS)},
}


def _check(nodes):
    handles = set()
    for path, props in nodes.items():
        if (path.startswith(("/cpus@", "/psci@", "/timer@")) or
                (path not in CPUS and (path == "/cpus/cpu" or path.startswith("/cpus/cpu@")
                                       or props.get("device_type", b"").split(b"\0", 1)[0] == b"cpu"))):
            raise ValueError("Unexpected CPU or timer topology")
        # This fixed guest uses a 256-bit set. Check all nodes, since an
        # otherwise unrelated node can also claim a route's provider ID.
        if "linux,phandle" in props:
            raise ValueError("Unexpected AO5 provider alias")
        if "phandle" in props:
            handle = props["phandle"]
            if len(handle) != 4 or not 1 <= int.from_bytes(handle, "big") <= 255 or handle in handles:
                raise ValueError("Ambiguous or out-of-range AO5 handle")
            handles.add(handle)
    for path, expected in _EXPECTED.items():
        props = nodes.get(path, {})
        if props.get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
            raise ValueError("Disabled AO5 interrupt or CPU resource")
        if path == MMC and props.get("compatible") == SIMULATED_MMC:
            # Keep the observed emulator route distinct from the physical
            # Falcon binding, which readiness_hw requires independently.
            expected = dict(expected, compatible=SIMULATED_MMC)
        if any(props.get(key) != value for key, value in expected.items()):
            raise ValueError("Missing or changed AO5 interrupt or CPU resource")
        for key in props.keys() - expected.keys():
            if key.startswith(("interrupt", "#interrupt", "msi-")):
                raise ValueError("Unexpected interrupt routing override")


def validate(data: bytes) -> dict:
    """Admit the observed static routing only. Never return raw DTB strings."""
    from . import ram_map

    if not isinstance(data, (bytes, bytearray)) or not 40 <= len(data) <= 0x80000:
        raise ValueError("Expected a bounded AO5 device tree")
    data = bytes(data)
    try:
        # Validate declared section sizes before the structure walk. The
        # separate RAM audit owns the memory reservations themselves.
        tuple(ram_map.reservations(data))
        nodes = ram_map._nodes(data)
    except (ValueError, struct.error):
        raise ValueError("Malformed AO5 device tree") from None
    if struct.unpack_from(">I", data, 28)[0] != 0:
        raise ValueError("Unexpected AO5 primary CPU")
    _check(nodes)
    # Report only the fixed INTIDs. PPI indices start at 16, SPIs at 32.
    # HWTCON ordering follows src/display_completion.rs and hw/arm/amaro.c.
    binding = "simulated_mmc" if nodes[MMC]["compatible"] == SIMULATED_MMC else "falcon_blk"
    return dict(hardware_ready=False, storage_binding=binding, cpu_count=2, boot_cpu=0, timer_hz=13_000_000,
                virtual_timer_ppi=11, touch_eint=15,
                intids=dict(maintenance=25, virtual_timer=27, uart=56, eint=118,
                            i2c2=149, mmc=52, wb_frame_done=204, lut_frame_done=216, lut_release=215))
