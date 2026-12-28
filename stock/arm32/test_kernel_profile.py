"""Generated, non-executable format samples for offline p1 identification."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from qemu import ram_map
from . import kernel_profile as kp, user_area as ua
from .test_user_area import fixture, receipts


def dtb(source):
    return subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb"], input=source.encode(),
                          check=True, capture_output=True, timeout=10).stdout


def sample(binding="falcon_blk", *, width=1272):
    tree = dtb(f"""/dts-v1/; / {{
        model = "MT8113 Bellatrix device for AO5";
        #address-cells = <2>; #size-cells = <2>;
        memory@40000000 {{ reg = <0 0x40000000 0 0x40000000>; }};
        hwtcon_v2@14000000 {{ epd {{ panel_width = <{width}>; panel_height = <1696>; }}; }};
        mmc@11230000 {{ compatible = "{binding}"; }};
    }};""")
    kernel = bytes(36) + struct.pack("<3I", 0x016f2818, 0, 96) + bytes(48)
    ramdisk = b"070701" + bytes(104)
    return dtb(f"""/dts-v1/; / {{
        #address-cells = <1>;
        images {{
            kernel {{ type = "kernel"; arch = "arm"; os = "linux"; compression = "none";
                      data = [{kernel.hex(' ')}]; load = <0x40008000>; entry = <0x40008000>; }};
            ramdisk {{ type = "ramdisk"; arch = "arm"; os = "linux"; compression = "none";
                       data = [{ramdisk.hex(' ')}]; load = <0x44080000>; }};
            fdt-mt8113-ao5 {{ type = "flat_dt"; arch = "arm"; compression = "none";
                              data = [{tree.hex(' ')}]; load = <0x44000000>; }};
        }};
        configurations {{
            default = "conf-mt8113-ao5";
            conf-mt8113-ao5 {{ kernel = "kernel"; ramdisk = "ramdisk"; fdt = "fdt-mt8113-ao5"; }};
        }};
    }};""")


class KernelProfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = sample()

    def check(self, data, *, size=None):
        result = kp.inspect(lambda p, n: data[p:p+n], len(data) if size is None else size)
        for field in ("authenticity_verified", "boot_verified", "firmware_version_verified", "hardware_ready"):
            self.assertFalse(result[field])
        return result

    def test_tree_and_header_only(self):
        for binding, expected in (("falcon_blk", "falcon_blk"),
                                  ('mediatek,mt8518-mmc", "mediatek,mt8516-mmc', "mediatek-mmc"),
                                  ("PRIVATE", "other")):
            data = sample(binding)
            report = self.check(data)
            self.assertEqual(report["status"], "matched")
            self.assertEqual(report["embedded_storage_binding"], expected)
            self.assertNotIn("PRIVATE", json.dumps(report))
            self.assertEqual(report["fit_bytes"], len(data))
            self.assertEqual(report, self.check(data, size=kp.SIZE))

    def test_bad_inputs_and_bounded_reads(self):
        raw = self.raw
        offsets = {}
        ram_map._nodes(raw, offsets=offsets)
        with self.assertRaises(ValueError):
            ram_map._nodes(raw, max_tokens=4)
        with self.assertRaises(ValueError):
            ram_map._nodes(raw, max_tokens=0)
        for offset in (0, 8, 12, 16, 20, 35, 39, offsets["/images/kernel", "data"] + 36,
                       offsets["/images/kernel", "data"] + 44, offsets["/images/kernel", "arch"],
                       offsets["/images/kernel", "entry"], offsets["/images/ramdisk", "data"],
                       offsets["/images/fdt-mt8113-ao5", "load"], offsets["/configurations", "default"]):
            altered = bytearray(raw)
            altered[offset] ^= 1
            with self.subTest(offset=offset):
                self.assertEqual(self.check(bytes(altered))["status"], "unrecognized")
        for malformed in (raw[:-1], raw + bytes(1), sample(width=1273), bytes(1024)):
            self.assertEqual(self.check(malformed)["status"], "unrecognized")

        calls = []

        def huge(pos, count):
            calls.append((pos, count))
            return raw[:4] + bytes.fromhex("ffffffff") + raw[8:40]

        self.assertEqual(kp.inspect(huge, kp.SIZE)["status"], "unrecognized")
        self.assertEqual(calls, [(0, 40)])
        self.assertEqual(kp.inspect(huge, kp.SIZE + 1)["status"], "unrecognized")
        self.assertEqual(len(calls), 1)

        def broken(*args):
            raise OSError("PRIVATE")

        self.assertNotIn("PRIVATE", json.dumps(kp.inspect(broken, kp.SIZE)))

    def test_receipted_partition_and_metadata_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pieces = ua.PARTS[:1]
            fixture(folder, pieces)
            path = folder / pieces[0].name
            with path.open("r+b") as image:
                image.write(self.raw)
            receipts(folder, pieces)
            report = ua.audit(folder)
            self.assertEqual(report["integrity"], "partial")
            self.assertEqual(report["critical_content"]["p1"], "other")
            self.assertEqual(report["kernel_profile"]["status"], "matched")
            self.assertFalse(report["content_warnings"])
            for status, result in (("matched", 0), ("unrecognized", 1)):
                cmd = [sys.executable, "-m", "stock.arm32.user_area", "--kernel-metadata", path]
                proc = subprocess.run(cmd, capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, result)
                self.assertFalse(proc.stderr)
                self.assertNotIn(str(path).encode(), proc.stdout)
                row = json.loads(proc.stdout)
                self.assertEqual(row["kernel_profile"]["status"], status)
                self.assertEqual(row["verified_bytes"], 0)
                if not result:
                    with path.open("r+b") as image:
                        image.write(b"X")
            self.assertNotIn("kernel_profile", ua.audit(folder))
            receipts(folder, pieces)
            self.assertTrue(ua.audit(folder)["content_warnings"])


if __name__ == "__main__":
    unittest.main()
