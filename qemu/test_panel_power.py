"""The starting device-tree settings alone do not describe the running panel."""
import json
from pathlib import Path
import unittest

from . import panel_power
from .test_panel_power_map import CAPTURE, FIXTURE, tree

BOOT = [
    "of_get_named_gpiod_flags: parsed 'epd-pmic-en' property of node '/i2c@11007000/fiti@3C[0]' - status (0)",
    "of_get_named_gpiod_flags: parsed 'epd-en-ts' property of node '/i2c@11007000/fiti@3C[0]' - status (0)",
    "fiti 0-003c: fp9937 for display",
    "fiti_update_setting(1600), XON_DELAY=500, XON_LEN=2510, VGH_EXT=0, VGHNM_EXT=1500, VDD_nightmode_delay=3010",
    "INFO:mount /dev/mmcblk0p2 to /mnt/wfm OK",
    "INFO:find_file:165 Found private-example.bin.gz",
    "INFO:find 1 waveform files",
    "INFO:Loading: /lib/modules/hwtcon_v2.ko waveform_path=/mnt/wfm/waveform_to_use/private-example.bin.gz",
    "[HWTCON ERR]enter hwtcon probe @hwtcon_probe,1633",
    "[HWTCON ERR]hwtcon parse dts for sw_hgd failed,use default 0(EVT) @hwtcon_epd_init_device_info,133",
    "fiti_update_setting(1600), XON_DELAY=500, XON_LEN=2500, VGH_EXT=0, VGHNM_EXT=1500, VDD_nightmode_delay=3000",
    "INFO:Loaded module /lib/modules/hwtcon_v2.ko waveform_path=/mnt/wfm/waveform_to_use/private-example.bin.gz (12 bytes)",
]


def log(lines):
    return "".join(f"[    0.{i:06d}] {row}\n" for i, row in enumerate(lines)).encode()


class Timeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dtb = tree(FIXTURE)

    def reject(self, data):
        with self.assertRaises(ValueError) as failure:
            panel_power.validate(self.dtb, data)
        self.assertNotRegex(str(failure.exception), r"private|\.gz|/|0x")

    def test_sequence_and_privacy(self):
        result = panel_power.validate(self.dtb, log(["private-user", *BOOT]))
        self.assertNotRegex(json.dumps(result), r"private|\.gz|/|vcom")
        self.assertEqual(result["before_probe"]["xon_len"], 2510)
        self.assertEqual(result["during_probe"]["xon_len"], 2500)
        self.assertEqual(result["waveform_bytes_checked"], 0)
        self.assertTrue(result["review_required"])
        for flag in ("hardware_ready", "power_good_verified", "power_off_verified",
                     "driver_match_verified", "physical_output_allowed", "temperature_verified"):
            self.assertIs(result[flag], False)
        self.assertEqual(result, json.loads((Path(__file__).resolve().parents[1] /
                                              "docs/panel-power.json").read_bytes()))

    def test_missing_duplicate_out_of_order_and_partial_events(self):
        for i in range(len(BOOT)):
            with self.subTest(event=i):
                self.reject(log(BOOT[:i] + BOOT[i+1:]))
                self.reject(log(BOOT[:i+1] + BOOT[i:]))
                self.reject(log(BOOT[:i] + [BOOT[i][:-1]] + BOOT[i+1:]))
                swapped = BOOT.copy()
                swapped[i-1], swapped[i] = swapped[i], swapped[i-1]
                self.reject(log(swapped))

    def test_bad_timing_and_ambiguous_selection(self):
        for old, new in (("epd-en-ts", "epd-pmic-en"), ("0-003c", "0-003d"), ("9937", "9935"),
                         ("2510", "2500"), ("3010", "3000"), ("2500", "2510"), ("3000", "3010"),
                         ("500,", "510,"), ("1500,", "1499,"), ("mmcblk0p2", "mmcblk0p1"),
                         ("find 1", "find 2"), ("private-example", "different"),
                         ("waveform_to_use", "unrelated"), ("0.000011", "0.000010")):
            with self.subTest(field=old):
                original = log(BOOT)
                data = original.replace(old.encode(), new.encode(), 1)
                self.assertNotEqual(data, original)
                self.reject(data)
        self.reject(log(BOOT).replace(b"private-example", b"../private"))
        self.reject(log(BOOT + ["fiti error: private"]))
        self.reject(log(BOOT).replace(b"LEN=2500", b"LEN=2510").replace(b"delay=3000", b"delay=3010"))

    def test_log_bounds(self):
        for invalid in (None, b"", bytes(1), log(BOOT) + b"\xff", log(BOOT) + b"x" * (4 << 20)):
            self.reject(invalid)

    @unittest.skipUnless(CAPTURE.is_file() and (CAPTURE.parents[1] / "dmesg.txt").is_file(),
                         "local AO5 capture required")
    def test_saved_sequence(self):
        actual = panel_power.validate(CAPTURE.read_bytes(), (CAPTURE.parents[1] / "dmesg.txt").read_bytes())
        self.assertEqual(actual, panel_power.validate(self.dtb, log(BOOT)))


if __name__ == "__main__":
    unittest.main()
