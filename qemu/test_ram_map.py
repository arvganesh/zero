"""Check AO5 RAM shelf placement offline with one compiled ELF and synthetic DTBs."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from qemu import native_image, ram_map as layout, ram_shelf, room

IOMEM = """40000000-42ffffff : System RAM
  40008000-40ffffff : Kernel code
  41100000-41480df7 : Kernel data
43500000-445fffff : System RAM
45600000-5effffff : System RAM
5f400000-7fffffff : System RAM
"""


def tree(*, extra="", reserve="", replace=None):
    nodes = []
    for name, (a, b) in layout.STATIC.items():
        unmapped = "no-map;" if not 0x44400000 <= a < 0x44600000 else ""
        nodes.append(f"{name} {{ reg = <0 {a:#x} 0 {b-a:#x}>; {unmapped} }};")
    src = f"""/dts-v1/;
    /memreserve/ 0x44000000 0x10000;
    /memreserve/ 0x44080000 0x2a6600;
    {reserve}
    / {{
        #address-cells = <2>; #size-cells = <2>;
        memory@40000000 {{ device_type = "memory"; reg = <0 0x40000000 0 0x40000000>; }};
        chosen {{
            linux,initrd-start = <0 0x44080000>;
            linux,initrd-end = <0 0x44326600>;
        }};
        reserved-memory {{
            #address-cells = <2>; #size-cells = <2>; ranges;
            {' '.join(nodes)}
            {extra}
        }};
    }};
    """
    if replace:
        assert replace[0] in src
        src = src.replace(*replace, 1)
    return subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb", "-S", "65536"],
                                   input=src.encode())


def change(data, at, value):
    result = bytearray(data)
    struct.pack_into(">I", result, at, value)
    return bytes(result)


class Map(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = (Path(os.getenv("CARGO_TARGET_DIR", BASE / "target")) / "ram-map-tests").resolve()
        atlas, _ = room.fonts(out)

        def build(features):
            subprocess.run(["cargo", "build", "--release", "--offline", "--locked", "--target",
                            "armv7a-none-eabi", "--bin", "micro", "--features", features],
                           cwd=BASE, env=dict(os.environ, CARGO_TARGET_DIR=str(out),
                                              INKLAB_ATLAS=str(atlas)), check=True)
            return (out / "armv7a-none-eabi/release/micro").read_bytes()

        cls.cable = build("bellatrix-cable")
        cls.live = build("bellatrix-reader")
        cls.usb = build("bellatrix-usb")
        cls.power = build("bellatrix-power")
        cls.mdp = build("ram-shelf,bellatrix-mdp")
        cls.elf = build("ram-shelf")
        cls.dtb = tree()
        cls.size = len(ram_shelf.pack([(0, b"A")]))

    def check(self, dtb=None, *, size=None, iomem=None):
        return layout.validate(self.dtb if dtb is None else dtb, self.elf,
                               self.size if size is None else size, iomem=iomem)

    def test_guest_and_linux_have_different_owners(self):
        data = self.check(iomem=IOMEM)
        self.assertFalse(data["hardware_ready"])
        self.assertEqual(data["shelf"]["loaded_end"], 0x48003000)
        self.assertEqual(data["shelf"]["end"], 0x49000000)
        self.assertEqual(data["dtb"]["end"], 0x44010000)
        self.assertEqual(data["dtb"]["window_end"], 0x44080000)
        self.assertEqual(data["hwtcon_private"]["end"], 0x4553AC00)
        linux = data["stock_linux"]
        self.assertTrue(linux["shelf_in_system_ram"])
        self.assertEqual(linux["shelf_named_overlaps"], [])
        self.assertEqual({r["owner"] for r in linux["kernel_overlaps"]}, {"Kernel code", "Kernel data"})
        self.assertIsNone(self.check()["stock_linux"])
        result = self.check(iomem=IOMEM + "  48ffffff-49000003 : extra\n")
        self.assertEqual(result["stock_linux"]["shelf_named_overlaps"],
                         [dict(start=0x48ffffff, end=0x49000000, name="extra")])

    def test_usb_identity(self):
        def validate(elf, **kwargs):
            return native_image.audit(elf, ram_shelf=True, bellatrix=True, **kwargs)

        self.assertEqual(validate(self.usb, usb=True)["profile"], "bellatrix-usb")
        self.assertEqual(validate(self.live, usb=True, power=True)["profile"], "bellatrix-reader")
        for elf, flags in [(self.live, dict(usb=True)), (self.live, dict(power=True)), (self.usb, {}), (self.mdp, dict(usb=True)),
                           (self.usb, dict(usb=True, power=True)),
                           (self.usb.replace(b"ZERO-USB-ECM", b"ZERO-USB-XXX"), dict(usb=True))]:
            with self.assertRaises(ValueError):
                validate(elf, **flags)
        with self.assertRaises(ValueError):
            layout.validate(self.dtb, self.usb, self.size, bellatrix=True, usb=True)
        with patch("qemu.usb_map.validate", return_value={}):
            layout.validate(self.dtb, self.usb, self.size, bellatrix=True, usb=True)
            for start in (0x4200f000, 0x4a000000, 0x4afff000):
                reserved = tree(extra=f"foreign@{start:x} {{ reg = <0 {start:#x} 0 0x1000>; }};")
                with self.assertRaisesRegex(ValueError, "overlap"):
                    layout.validate(reserved, self.usb, self.size, bellatrix=True, usb=True)

    def test_local_boot_requires_a_separate_connector_page(self):
        flags = dict(bellatrix=True, power=True, usb=True, cable=True)
        identity = native_image.audit(self.cable, ram_shelf=True, **flags)
        self.assertEqual(identity["profile"], "bellatrix-cable")
        for key in ("usb", "power", "bellatrix", "cable"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                native_image.audit(self.cable, ram_shelf=True, **{**flags, key: False})
        with self.assertRaisesRegex(ValueError, "Cable policy marker"):
            native_image.audit(self.live, ram_shelf=True, **flags)
        with patch("qemu.usb_map.validate"), patch("qemu.pmic_map.validate"):
            layout.validate(self.dtb, self.cable, self.size, **flags)
            for start in (0x42011000, 0x42011fff):
                reserved = tree(extra=f"foreign@{start:x} {{ reg = <0 {start:#x} 0 1>; }};")
                with self.assertRaisesRegex(ValueError, "overlap"):
                    layout.validate(reserved, self.cable, self.size, **flags)

    def test_power_identity(self):
        def audit(image, *, power=True):
            return native_image.audit(image, ram_shelf=True, bellatrix=True, power=power)

        self.assertEqual(audit(self.power)["profile"], "bellatrix-power")
        with self.assertRaisesRegex(ValueError, "telemetry"):
            audit(self.power, power=False)
        with self.assertRaisesRegex(ValueError, "telemetry"):
            audit(self.mdp)
        with self.assertRaisesRegex(ValueError, "telemetry"):
            audit(self.power.replace(b"ZERO-PMIC-RO", b"ZERO-PMIC-XX"))
        with self.assertRaises(ValueError):
            native_image.audit(self.elf, ram_shelf=True, power=True)
        # Our partial, memory-only tree cannot establish the I2C route.
        with self.assertRaises(ValueError):
            layout.validate(self.dtb, self.power, self.size, bellatrix=True, power=True)

    def test_mdp_reservation_and_identity(self):
        data = layout.validate(self.dtb, self.mdp, self.size, iomem=IOMEM, bellatrix=True)
        self.assertIn(dict(start=0x41400000, end=0x41480df8, guest="MDP output and padding",
                           owner="Kernel data"), data["stock_linux"]["kernel_overlaps"])
        with self.assertRaisesRegex(ValueError, "overlap"):
            layout.validate(tree(reserve="/memreserve/ 0x41500000 1;"),
                            self.mdp, self.size, bellatrix=True)
        with self.assertRaisesRegex(ValueError, "profile"):
            layout.validate(self.dtb, self.mdp, self.size)
        with self.assertRaisesRegex(ValueError, "profile"):
            layout.validate(self.dtb, self.elf, self.size, bellatrix=True)
        with self.assertRaisesRegex(ValueError, "MDP display evidence"):
            layout.validate(self.dtb, self.mdp.replace(b"ZERO-MDP-Y8", b"ZERO-MDP-Y4"),
                            self.size, bellatrix=True)

    def test_shelf_extent(self):
        self.check(size=ram_shelf.HEADER + ram_shelf.PAGE * ram_shelf.MAX_RECORDS)
        for size in (0, True, 1.5, 4096, self.size-1, self.size+1, layout.SHELF_SIZE + 4096):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.check(size=size)
        for base in (0x42e00000, 0x45400000, 0x47ffffff, 0x7f200000, 0x41800000):
            with patch.object(layout, "SHELF_START", base), self.assertRaises(ValueError):
                self.check()

    def test_firmware_and_slot_intersections(self):
        for point in (0x40000000, 0x40200000, 0x40300000, 0x40800000, 0x41000000, 0x41dfffff,
                      0x4407ffff, 0x44080000, 0x48000000, 0x48ffffff):
            for dtb in (tree(reserve=f"/memreserve/ {point:#x} 1;"),
                        tree(extra=f"x {{ reg = <0 {point:#x} 0 1>; }};")):
                with self.subTest(point=hex(point)), self.assertRaises(ValueError):
                    self.check(dtb)
        # Touching the half-open shelf boundaries is permitted.
        self.check(tree(extra="outside { reg = <0 0x47ffffff 0 1 0 0x49000000 0 1>; };"))

    def test_guest_reservation_capacity(self):
        # Exercise both sources of ranges. The DTB slot is guarded separately.
        extra = "extra { reg = <0 0x49000000 0 1 0 0x49000001 0 1>; };"
        count = 128 - len(layout.STATIC) - 1 - 2
        header = "".join(f"/memreserve/ {0x49000100+i:#x} 1;\n" for i in range(count))
        result = self.check(tree(reserve=header, extra=extra))
        self.assertEqual(len(result["reservations"]), 128)
        with self.assertRaisesRegex(ValueError, "Too many AO5 reservations"):
            self.check(tree(reserve=header + "/memreserve/ 0x49000200 1;", extra=extra))

    def test_incomplete_or_changed_map(self):
        with self.assertRaisesRegex(ValueError, "CPU0"):
            self.check(change(self.dtb, 28, 1))
        for replacement in [
            ("0x40000000 0 0x40000000", "0x40000000 0 0x20000000"),
            ("#address-cells = <2>", "#address-cells = <1>"),
            ("0x44326600", "0x44326601"), ("0x10000;", "0x0fff0;"),
            ("0x44000000 0x10000", "0x44100000 0x10000"),
            ("0x44080000 0x2a6600", "0x44080000 0x2a6601"),
            ("ranges;", "ranges = <0 0 0 0 0 1>;"),
            ("no-map;", ""), ("pipeline_region", "missing"),
            ("chosen {", 'memory@1 { device_type="memory"; reg=<0 1 0 1>; }; chosen {'),
        ]:
            with self.subTest(change=replacement), self.assertRaises(ValueError):
                self.check(tree(replace=replacement))
        for prop in ("size = <0 16>", "reg = <0 0x49000000 0>", "reg = <0 0x49000000 0 0>",
                     "reg = <0 0x80000000 0 1>", "reg = <0 0x49000000 0 1>; size = <0 1>"):
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                self.check(tree(extra=f"other {{ {prop}; }};"))

    def test_malformed_dtb_and_elf(self):
        start, = struct.unpack_from(">I", self.dtb, 8)
        bad = [b"", self.dtb[:-1], self.dtb+b"x", change(self.dtb, 8, 0xffffffff),
               change(self.dtb, 16, start - 8), change(self.dtb, start, 9),
               change(self.dtb, 36, 5), change(self.dtb, start+12, 0xffffffff),
               self.dtb[:39]]
        # A second instance of a property is ambiguous even with the same value.
        first = start + 8
        bad.append(change(self.dtb, first + 16 + 8, struct.unpack_from(">I", self.dtb, first + 8)[0]))
        for dtb in bad:
            with self.assertRaises(ValueError):
                self.check(dtb)
        for elf in (self.elf[:-1], b"QEMU", self.elf.replace(b"ZERO-AO5-V1:\x8f", b"ZERO-AO5-V1:\x0f")):
            with self.assertRaises(ValueError):
                layout.validate(self.dtb, elf, self.size)

    def test_invalid_linux_map(self):
        for text in ("", IOMEM[:-10], IOMEM.replace("40008000", "00000000"),
                     IOMEM.replace("Kernel code", "Kernel data"), IOMEM + IOMEM):
            with self.assertRaises(ValueError):
                self.check(iomem=text)

    def test_local_capture_if_present(self):
        saved = BASE.parent / "pw7-diagnostics/live"
        if not (saved / "hardware.dtb").is_file():
            self.skipTest("Private saved DTB unavailable")
        iomem = (saved / "iomem.txt")
        data = self.check((saved / "hardware.dtb").read_bytes(),
                          iomem=iomem.read_text() if iomem.is_file() else None)
        self.assertEqual(data["dtb"]["end"], 0x44015080)
        self.assertEqual(data["dtb"]["shortfall"], 128)


if __name__ == "__main__":
    unittest.main()
