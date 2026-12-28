"""Synthetic boot-area profiles. No archive inputs or retained images."""
import hashlib
import json
import unittest
from unittest.mock import patch

from . import amaro_reference, boot_profile as profile


def reference(data):
    return len(data), hashlib.sha256(data).hexdigest()


def place(image, offset, data):
    return image[:offset] + data + image[offset + len(data):]


class BootProfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Independent offsets keep these tests sensitive to placement errors.
        blank = bytes(4_194_304)
        cls.parts = {"bl2.img": b"sample-one", "u-boot.bin": b"sample-two-longer",
                     "tee.img": b"sample-three"}
        cls.resume = b"sample-four"
        cls.boot0 = blank
        for offset, name in ((0, "bl2.img"), (524_288, "u-boot.bin"), (1_572_864, "tee.img")):
            cls.boot0 = place(cls.boot0, offset, cls.parts[name])
        cls.boot1 = place(place(blank, 0, b"opaque-example"), 524_288, cls.resume)

    def setUp(self):
        self.enterContext(patch.dict(amaro_reference.INPUTS,
                                     {name: reference(data) for name, data in self.parts.items()}))
        self.enterContext(patch.object(profile, "QUICKBOOT", reference(self.resume)))

    def check(self, left, right, status="review"):
        report = profile.inspect(left, right)
        self.assertEqual(report["status"], status)
        self.assertEqual(report["reference"], "5.20.3")
        self.assertIs(bool(report["warnings"]), status == "review")
        self.assertIs(report["hardware_ready"], False)
        self.assertIs(report["firmware_version_verified"], False)
        self.assertIs(report["payload_validity_verified"], False)
        self.assertEqual(report["recovery"], "unverified")
        self.assertNotRegex(json.dumps(report), r"sample-|opaque-|[a-fA-F0-9]{64}|[/\\]")
        return report

    def test_match_and_unprofiled_boot1_bytes(self):
        report = self.check(self.boot0, self.boot1, "matched")
        self.assertEqual(report["components"], dict.fromkeys(("bl2", "u_boot", "tee", "quickboot"), "matched"))
        self.assertEqual(report["boot0_padding"], "all-00")
        self.assertEqual(report["boot1_prefix"], "other")
        self.assertFalse(report["boot_pair_reversed"])
        for offset in (0, 16_503, 16_504, 0x070000, 0x080000 + len(self.resume), len(self.boot1) - 1):
            with self.subTest(offset=offset):
                self.assertEqual(profile.inspect(self.boot0, place(self.boot1, offset, b"!")), report)

    def test_one_pair_detects_reversal_even_when_both_captures_agree(self):
        swapped = self.check(self.boot1, self.boot0)
        self.assertTrue(swapped["boot_pair_reversed"])
        self.assertIn("Boot areas appear reversed", swapped["warnings"])
        self.assertEqual(swapped, profile.inspect(self.boot1, self.boot0))
        # Seeing just one opposite component is insufficient evidence.
        for image in (self.boot0, self.boot1):
            self.assertFalse(self.check(image, image)["boot_pair_reversed"])

    def test_last_component_byte_and_displaced_quickboot(self):
        for key, index, start, payload in (("bl2", 0, 0, self.parts["bl2.img"]),
                                           ("u_boot", 0, 524_288, self.parts["u-boot.bin"]),
                                           ("tee", 0, 1_572_864, self.parts["tee.img"]),
                                           ("quickboot", 1, 524_288, self.resume)):
            with self.subTest(key=key):
                pair = [self.boot0, self.boot1]
                pair[index] = place(pair[index], start + len(payload) - 1, b"!")
                report = self.check(*pair)
                self.assertEqual(report["components"][key], "different")
                self.assertEqual(len(report["warnings"]), 1)
                self.assertFalse(report["boot_pair_reversed"])
        shifted = place(self.boot1, 524_288, b"\0" + self.resume)
        self.assertEqual(self.check(self.boot0, shifted)["components"]["quickboot"], "different")

    def test_zero_or_erased_resume_and_prefix(self):
        for byte, expected in ((b"\x00", "all-00"), (b"\xff", "all-ff")):
            with self.subTest(expected=expected):
                missing = place(self.boot1, 524_288, byte * len(self.resume))
                report = self.check(self.boot0, missing)
                self.assertEqual(report["components"]["quickboot"], "missing")
                self.assertEqual(report["warnings"], ["QuickBoot range is blank"])
                erased = place(self.boot1, 0, byte * 16_504)
                erased = place(erased, 16_504, b"!")
                report = self.check(self.boot0, erased)
                self.assertEqual(report["boot1_prefix"], expected)
                self.assertEqual(report["warnings"], ["Boot1 prefix is blank"])
                self.check(self.boot0, place(erased, 16_503, b"!"), "matched")

    def test_first_and_last_byte_of_every_padding_gap(self):
        for offset in (len(self.parts["bl2.img"]), 524_287, 524_288 + len(self.parts["u-boot.bin"]),
                       1_572_863, 1_572_864 + len(self.parts["tee.img"]), len(self.boot0) - 1):
            with self.subTest(offset=offset):
                report = self.check(place(self.boot0, offset, b"\xff"), self.boot1)
                self.assertEqual(report["boot0_padding"], "unexpected")
                self.assertEqual(report["warnings"], ["Unexpected boot0 padding"])

    def test_wrong_sizes_types_and_overlapping_ranges(self):
        for bad in (b"opaque-bad", self.boot1[:-1], self.boot0 + b"!", None, bytearray(self.boot1)):
            for pair in ((bad, self.boot1), (self.boot0, bad)):
                with self.assertRaisesRegex(ValueError, "^Expected two complete 4 MiB boot areas$"):
                    profile.inspect(*pair)
        for key, size in (("bl2.img", 524_289), ("u-boot.bin", 1_048_577), ("tee.img", 0)):
            with patch.dict(amaro_reference.INPUTS, {key: (size, "")}), self.assertRaises(ValueError):
                profile.inspect(self.boot0, self.boot1)
        with patch.object(profile, "QUICKBOOT", (4_194_304, "")), self.assertRaises(ValueError):
            profile.inspect(self.boot0, self.boot1)


if __name__ == "__main__":
    unittest.main()
