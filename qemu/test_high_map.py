"""Offline ELF and reservation checks for the high-memory AO5 RAM reader."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import amaro
from qemu import boot_fit, native_image as image, ram_map, ram_shelf, room
from qemu.test_pmic_map import SOURCE as PMIC_SOURCE
from qemu.test_ram_map import IOMEM, tree


POWER = dict(high=True, store=True, bellatrix=True, stock_return=True, boot_watch=True,
             live_watch=True, live_journal=True, power=True, live_power=True)


def power_tree(source=PMIC_SOURCE, *, reserve=""):
    # Merge the two synthetic root nodes while retaining the RAM fixture's
    # exact 64 KiB DTB slot and both /memreserve/ records.
    nodes = source.split("/ {", 1)[1].rsplit("};", 1)[0]
    return tree(replace=("#address-cells = <2>; #size-cells = <2>;", nodes), reserve=reserve)


def named(first, last):
    # Insert a child into the matching System RAM bank. Linux ends are inclusive.
    following = "45600000-" if first < 0x44600000 else "5f400000-"
    return IOMEM.replace(following, f"  {first:08x}-{last:08x} : reserved\n{following}")


class HighMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = (Path(os.getenv("CARGO_TARGET_DIR", BASE / "target")) / "high-map-tests").resolve()
        atlas, _ = room.fonts(out)
        cls.path = out / "armv7a-none-eabi/release/micro"

        def build(features):
            subprocess.run(["cargo", "build", "--offline", "--locked", "--release", "--target",
                            "armv7a-none-eabi", "--bin", "micro", "--features", features],
                           cwd=BASE, env=dict(os.environ, CARGO_TARGET_DIR=str(out),
                                              INKLAB_ATLAS=str(atlas)), check=True)
            return cls.path.read_bytes()

        cls.low = build("ram-shelf")
        cls.lid = build("sim-lid")
        cls.mdp = build("high-ram,bellatrix-mdp")
        cls.returning = build("sim-stock-return")
        cls.toprgu = build("sim-toprgu")
        cls.watch = build("sim-boot-watch")
        cls.live = build("sim-live-watch")
        cls.journal = build("sim-journal")
        cls.live_journal = build("sim-live-journal")
        cls.live_power = build("sim-live-power")
        cls.low_power = build("bellatrix-power")
        cls.high = build("high-ram")
        cls.size = len(ram_shelf.pack([(0, b"A")]))
        cls.dtb = tree()

    def check(self, dtb=None, iomem=IOMEM):
        return ram_map.validate(self.dtb if dtb is None else dtb, self.high, self.size,
                                iomem=iomem, high=True)

    def test_binary_contract(self):
        report = image.audit_file(self.path, high=True, ram_shelf=True)
        self.assertEqual(report["profile"], "high-ram")
        self.assertIn("high-ram", report["features"])
        self.assertEqual(report["entry"], 0x46008000)
        loads = report["segments"]
        self.assertEqual([s["flags"] for s in loads], ["RX", "R", "RW", "RW"])
        self.assertEqual(loads[0]["start"], 0x46008000)
        self.assertEqual(loads[2]["start"], 0x46200000)
        self.assertEqual(report["ro_headroom"], 0x46200000 - loads[1]["end"])
        self.assertEqual(report["rw_headroom"], 0x462fffc0 - loads[-1]["end"])
        self.assertFalse(report["hardware_ready"])
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.high)

    def test_profile_is_explicit_and_exclusive(self):
        with self.assertRaisesRegex(ValueError, "entry point"):
            image.audit(self.low, ram_shelf=True, high=True)
        with self.assertRaisesRegex(ValueError, "entry point"):
            image.audit(self.high, ram_shelf=True)
        with self.assertRaises(ValueError):
            image.audit(self.high, high=True)
        for flag in ("bellatrix", "power", "usb", "translated"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                image.audit(self.high, ram_shelf=True, high=True, **{flag: True})

    def test_lid_requires_its_own_diskless_profile(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, lid=True)
        report = image.audit(self.lid, **flags)
        self.assertEqual(report["profile"], "sim-lid")
        self.assertFalse(report["hardware_ready"])
        for flag in (*flags, "power", "store", "stock_return", "usb"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                image.audit(self.lid, **{**flags, flag: not flags.get(flag)})
        for marker in (image.LID_MARKER, image.LID_INPUT):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                image.audit(self.lid.replace(marker, bytes(len(marker))), **flags)
        with self.assertRaises(ValueError):
            image.audit(self.mdp, **flags)

    def test_high_mdp_profile_is_diskless_and_exclusive(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True)
        identity = image.audit(self.mdp, **flags)
        self.assertEqual(identity["profile"], "high-ram-mdp")
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertTrue({"high-ram", "ram-shelf", "bellatrix-mdp"} <= set(identity["features"]))
        self.assertEqual(identity["entry"], 0x46008000)
        self.assertFalse(identity["hardware_ready"])
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.mdp)
        for name in flags:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                image.audit(self.mdp, **{**flags, name: False})
        for name in ("power", "translated", "usb", "cable", "store"):
            with self.subTest(extra=name), self.assertRaises(ValueError):
                image.audit(self.mdp, **flags, **{name: True})
        # A copied marker elsewhere in .rodata must not satisfy this build.
        pos = identity["segments"][1]["offset"] + 128
        for remove in (True, False):
            altered = bytearray(self.mdp)
            if remove:
                altered = altered.replace(image.MDP_MARKER, bytes(len(image.MDP_MARKER)))
            altered[pos:pos + len(image.MDP_MARKER)] = image.MDP_MARKER
            with self.subTest(remove=remove), self.assertRaisesRegex(ValueError, "MDP marker"):
                image.audit(altered, **flags)

    def test_guest_reset_is_an_explicit_profile(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, stock_return=True)
        identity = image.audit(self.returning, **flags)
        self.assertEqual(identity["profile"], "sim-stock-return")
        self.assertIn("sim-stock-return", identity["features"])
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertEqual(identity["entry"], 0x46008000)
        self.assertFalse(identity["hardware_ready"])
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.returning)
        for name in flags:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                image.audit(self.returning, **{**flags, name: False})
        for name in ("power", "translated", "usb", "cable", "store"):
            with self.subTest(extra=name), self.assertRaises(ValueError):
                image.audit(self.returning, **flags, **{name: True})
        for invalid in (1, "yes", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                image.audit(self.returning, **{**flags, "stock_return": invalid})
        with self.assertRaisesRegex(ValueError, "stock return marker"):
            image.audit(self.mdp, **flags)

    def test_guest_reset_marker_position_and_confirmation(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True)
        marker = image.RETURN_MARKER
        original = self.returning
        loads = image.audit(original, **flags, stock_return=True)["segments"]
        self.assertIn(image.HIGH_MARKER + image.MDP_MARKER + marker, original)
        missing = original.replace(marker, bytes(len(marker)))
        with self.assertRaisesRegex(ValueError, "confirmation"):
            image.audit(missing, **flags)
        with self.assertRaisesRegex(ValueError, "stock return marker"):
            image.audit(missing, **flags, stock_return=True)
        prompt = image.RETURN_CONFIRMATION
        without_prompt = original.replace(prompt, bytes(len(prompt)))
        with self.assertRaisesRegex(ValueError, "confirmation"):
            image.audit(without_prompt, **flags, stock_return=True)
        for source, value, returning in (
                (original, marker, True), (missing, marker, True),
                (self.mdp, marker, False), (without_prompt, prompt, True),
                (self.mdp, prompt, False), (original, b"ZERO-GPT-RO", True),
                (original, b"ZERO-PMIC-RO", True)):
            for index in (0, 1):
                if value == prompt and returning and index == 1:
                    continue  # The confirmation can occur anywhere in .rodata.
                pos = loads[index]["offset"] + 128
                altered = bytearray(source)
                altered[pos:pos + len(value)] = value
                with self.subTest(value=value, index=index, returning=returning), self.assertRaises(ValueError):
                    image.audit(altered, **flags, stock_return=returning)

    def test_guest_reset_requires_the_high_mdp_map(self):
        def check(elf, iomem=IOMEM, returning=True):
            return ram_map.validate(self.dtb, elf, self.size, iomem=iomem, high=True,
                                    bellatrix=True, stock_return=returning)
        result = check(self.returning)
        self.assertEqual(result["work"], check(self.mdp, returning=False)["work"])
        self.assertEqual(result["stock_linux"]["kernel_overlaps"], [])
        self.assertFalse(result["hardware_ready"])
        for elf, iomem, enabled in ((self.returning, None, True), (self.mdp, IOMEM, True),
                                    (self.returning, IOMEM, False),
                                    (self.returning, named(0x477fffff, 0x477fffff), True)):
            with self.assertRaises(ValueError):
                check(elf, iomem, enabled)

    def test_compile_micro_rejects_swapped_reset_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(amaro, "TARGET", Path(tmp)), \
                patch.object(amaro.subprocess, "run"):
            path = Path(tmp) / "armv7a-none-eabi/release/micro"
            path.parent.mkdir(parents=True)
            profiles = {"high-ram,bellatrix-mdp": self.mdp, "sim-stock-return": self.returning,
                        "sim-toprgu": self.toprgu,
                        "sim-boot-watch": self.watch, "sim-live-watch": self.live,
                        "sim-live-power": self.live_power, "bellatrix-power": self.low_power,
                        "sim-journal": self.journal, "sim-live-journal": self.live_journal}
            for good, data in profiles.items():
                path.write_bytes(data)
                self.assertEqual(amaro.compile_micro(good), data)
                for bad in profiles.keys() - {good}:
                    with self.subTest(good=good, bad=bad), self.assertRaisesRegex(ValueError, "profile"):
                        amaro.compile_micro(bad)

    def test_toprgu_profile_and_grant(self):
        flags = dict(high=True, bellatrix=True, stock_return=True, toprgu=True)
        identity = image.audit(self.toprgu, ram_shelf=True, **flags)
        self.assertEqual(identity["profile"], "sim-toprgu")
        self.assertEqual(identity["features"][-2:], ["sim-stock-return", "sim-toprgu"])
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertFalse(identity["hardware_ready"])
        layout = ram_map.validate(self.dtb, self.toprgu, self.size, iomem=IOMEM, **flags)
        self.assertEqual(layout["segments"], identity["segments"])
        self.assertFalse(layout["hardware_ready"])
        self.assertEqual(layout["stock_linux"]["kernel_overlaps"], [])
        self.assertEqual(layout["toprgu"], dict(start=0x46000200, end=0x46000220, privileged_page=0x10007000))
        self.assertLessEqual(layout["toprgu"]["end"], identity["segments"][0]["start"])
        self.assertNotIn("live_watch", layout)
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.toprgu)
        for key, value in (("RGU_SLOT", 0x46000010), ("RGU_SLOT", 0x46007ff0),
                           ("RGU_SLOT", 0x46400200), ("RGU_BASE", 0x10008000)):
            with self.subTest(key=key, value=value), patch.object(image, key, value), \
                    self.assertRaisesRegex(ValueError, "grant placement"):
                ram_map.validate(self.dtb, self.toprgu, self.size, iomem=IOMEM, **flags)
        for iomem in (None, named(0x46000200, 0x4600021f)):
            with self.assertRaises(ValueError):
                ram_map.validate(self.dtb, self.toprgu, self.size, iomem=iomem, **flags)

    def test_toprgu_requires_exclusive_profile(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, stock_return=True, toprgu=True)
        for name in flags:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                image.audit(self.toprgu, **{**flags, name: False})
        for extra in ("boot_watch", "live_watch", "live_journal", "live_power", "power", "store",
                      "translated", "usb", "cable", "lid", "read_only"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                image.audit(self.toprgu, **flags, **{extra: True})
        for invalid in (1, "yes", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                image.audit(self.toprgu, **{**flags, "toprgu": invalid})
        for other in (self.returning, self.watch, self.live):
            with self.assertRaises(ValueError):
                image.audit(other, **flags)

    def test_toprgu_requires_independent_loaded_evidence(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, stock_return=True)
        segments = image.audit(self.toprgu, **flags, toprgu=True)["segments"]
        self.assertIn(image.RETURN_MARKER + image.RGU_MARKER, self.toprgu)
        self.assertEqual(image.RGU_WORDS, struct.pack("<4I", 0x46000200, 0xb9fffdff, 0x10007000, 0xefff8fff))
        for evidence in (image.RGU_MARKER, image.RGU_WORDS):
            missing = self.toprgu.replace(evidence, bytes(len(evidence)))
            for enabled in (True, False):
                with self.subTest(evidence=evidence, enabled=enabled), self.assertRaisesRegex(ValueError, "TOPRGU"):
                    image.audit(missing, **flags, toprgu=enabled)
            # Evidence in executable code or a duplicate cannot satisfy the .rodata contract.
            offset = segments[0]["offset"] + 128
            for source in (missing, self.toprgu):
                bad = bytearray(source)
                bad[offset:offset + len(evidence)] = evidence
                with self.assertRaisesRegex(ValueError, "TOPRGU"):
                    image.audit(bad, **flags, toprgu=True)
        for word in range(4):
            bad = bytearray(self.toprgu)
            bad[bad.index(image.RGU_WORDS) + 4 * word] ^= 1
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, "TOPRGU"):
                image.audit(bad, **flags, toprgu=True)

    def test_boot_watch_profile_and_layout(self):
        flags = dict(high=True, bellatrix=True, stock_return=True, boot_watch=True)
        identity = image.audit(self.watch, ram_shelf=True, **flags)
        self.assertEqual(identity["profile"], "sim-boot-watch")
        self.assertEqual(identity["features"][-2:], ["sim-stock-return", "sim-boot-watch"])
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertEqual(identity["entry"], 0x46008000)
        self.assertFalse(identity["hardware_ready"])
        result = ram_map.validate(self.dtb, self.watch, self.size, iomem=IOMEM, **flags)
        self.assertEqual(result["segments"], identity["segments"])
        self.assertEqual(result["stock_linux"]["kernel_overlaps"], [])
        self.assertEqual(result["work"], ram_map.validate(
            self.dtb, self.returning, self.size, iomem=IOMEM, high=True,
            bellatrix=True, stock_return=True)["work"])
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.watch)
        for name in flags:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                image.audit(self.watch, ram_shelf=True, **{**flags, name: False})
        for extra in ("power", "usb", "store", "translated", "cable"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                image.audit(self.watch, ram_shelf=True, **flags, **{extra: True})
        for invalid in (1, "yes", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                image.audit(self.watch, ram_shelf=True, **{**flags, "boot_watch": invalid})
        for elf, iomem in ((self.returning, IOMEM), (self.watch, None),
                           (self.watch, named(0x47400000, 0x47400000))):
            with self.assertRaises(ValueError):
                ram_map.validate(self.dtb, elf, self.size, iomem=iomem, **flags)

    def test_boot_watch_needs_unique_marker_and_protocol_in_rodata(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, stock_return=True)
        segments = image.audit(self.watch, **flags, boot_watch=True)["segments"]
        mark, words = image.BOOT_WATCH_MARKER, image.BOOT_WATCH_WORDS
        self.assertIn(image.HIGH_MARKER + image.MDP_MARKER + image.RETURN_MARKER + mark, self.watch)
        for evidence in (mark, words):
            missing = self.watch.replace(evidence, bytes(len(evidence)))
            for enabled in (True, False):
                with self.assertRaisesRegex(ValueError, "boot watch"):
                    image.audit(missing, **flags, boot_watch=enabled)
            for index in (0, 1):
                offset = segments[index]["offset"] + 128
                for source in (self.watch, missing):
                    if index == 1 and source == missing and evidence == words:
                        continue  # The words may occur anywhere in .rodata.
                    bad = bytearray(source)
                    bad[offset:offset + len(evidence)] = evidence
                    with self.subTest(index=index, evidence=evidence), self.assertRaisesRegex(ValueError, "boot watch"):
                        image.audit(bad, **flags, boot_watch=True)
            for source, options in ((self.returning, flags), (self.high, dict(high=True, ram_shelf=True)),
                                    (self.low, dict(ram_shelf=True))):
                bad = bytearray(source)
                bad[512:512 + len(evidence)] = evidence
                with self.assertRaisesRegex(ValueError, "boot watch"):
                    image.audit(bad, **options)
        for offset in (0, 4, 8, 12):
            bad = bytearray(self.watch)
            bad[bad.index(words) + offset] ^= 1
            with self.assertRaisesRegex(ValueError, "boot watch words"):
                image.audit(bad, **flags, boot_watch=True)

    def test_live_watch_profile_and_private_ram(self):
        flags = dict(high=True, bellatrix=True, stock_return=True, boot_watch=True, live_watch=True)
        identity = image.audit(self.live, ram_shelf=True, **flags)
        self.assertEqual(identity["profile"], "sim-live-watch")
        self.assertEqual(identity["features"][-3:], ["sim-stock-return", "sim-boot-watch", "sim-live-watch"])
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertFalse(identity["hardware_ready"])
        report = ram_map.validate(self.dtb, self.live, self.size, iomem=IOMEM, **flags)
        self.assertEqual(report["live_watch"], dict(boot_start=0x46400200, heartbeat_start=0x46400220,
                                                   end=0x46400230))
        self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
        self.assertFalse(report["hardware_ready"])
        self.assertEqual(report["segments"], identity["segments"])
        for misplaced in (0x46400010, 0x465ffff8, 0x46600020):
            with patch.object(image, "LIVE_WATCH_ADDRESS", misplaced), self.assertRaisesRegex(ValueError, "private reader"):
                ram_map.validate(self.dtb, self.live, self.size, iomem=IOMEM, **flags)
        for addr in (0x46400200, 0x4640021f, 0x46400220, 0x4640022f):
            with self.subTest(address=addr), self.assertRaises(ValueError):
                ram_map.validate(self.dtb, self.live, self.size, iomem=named(addr, addr), **flags)
            dtb = tree(reserve=f"/memreserve/ {addr:#x} 1;")
            with self.subTest(reservation=addr), self.assertRaises(ValueError):
                ram_map.validate(dtb, self.live, self.size, iomem=IOMEM, **flags)
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.live)
        for key in flags:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                image.audit(self.live, ram_shelf=True, **{**flags, key: False})
        for value in (1, "yes", None):
            with self.subTest(nonbool=value), self.assertRaises(ValueError):
                image.audit(self.live, ram_shelf=True, **{**flags, "live_watch": value})
        for key in ("power", "usb", "store", "translated", "cable"):
            with self.subTest(extra=key), self.assertRaises(ValueError):
                image.audit(self.live, ram_shelf=True, **flags, **{key: True})

    def test_live_watch_evidence_is_unique_and_loaded(self):
        flags = dict(ram_shelf=True, high=True, bellatrix=True, stock_return=True, boot_watch=True)
        segments = image.audit(self.live, live_watch=True, **flags)["segments"]
        mark, words = image.LIVE_WATCH_MARKER, image.LIVE_WATCH_WORDS
        self.assertIn(image.BOOT_WATCH_MARKER + mark, self.live)
        self.assertEqual(words, struct.pack("<2I", 0x46400220, 0xb9bffddf))
        for evidence in (mark, words):
            erased = self.live.replace(evidence, bytes(len(evidence)))
            for enabled in (True, False):
                with self.assertRaisesRegex(ValueError, "live watch"):
                    image.audit(erased, live_watch=enabled, **flags)
            for index in (0, 1):
                offset = segments[index]["offset"] + 128
                for source in (self.live, erased):
                    if source == erased and index == 1 and evidence == words:
                        continue  # The independent address can appear anywhere in .rodata.
                    altered = bytearray(source)
                    altered[offset:offset+len(evidence)] = evidence
                    with self.subTest(segment=index, evidence=evidence), self.assertRaisesRegex(ValueError, "live watch"):
                        image.audit(altered, live_watch=True, **flags)
            altered = bytearray(self.watch)
            altered[512:512+len(evidence)] = evidence
            with self.assertRaisesRegex(ValueError, "live watch"):
                image.audit(altered, **flags)

    def test_live_journal_profile_is_explicit_and_separate(self):
        flags = dict(high=True, store=True, bellatrix=True, stock_return=True,
                     boot_watch=True, live_watch=True, live_journal=True)
        identity = image.audit(self.live_journal, ram_shelf=True, **flags)
        self.assertEqual(identity["profile"], "sim-live-journal")
        self.assertEqual(identity["features"][-3:], ["sim-live-watch", "sim-journal", "sim-live-journal"])
        self.assertEqual(identity["feature_mask"], 0xcf)
        self.assertIs(identity["hardware_ready"], False)
        report = ram_map.validate(self.dtb, self.live_journal, self.size, iomem=IOMEM, **flags)
        self.assertEqual(report["live_watch"]["end"], 0x46400230)
        self.assertEqual(report["segments"], identity["segments"])
        self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
        self.assertIs(report["hardware_ready"], False)
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.live_journal)
        for key in flags:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                image.audit(self.live_journal, ram_shelf=True, **{**flags, key: False})
        for invalid in (1, "yes", None):
            with self.subTest(bad_flag=invalid), self.assertRaises(ValueError):
                image.audit(self.live_journal, ram_shelf=True, **{**flags, "live_journal": invalid})
        for key in ("power", "usb", "translated", "cable"):
            with self.subTest(extra=key), self.assertRaises(ValueError):
                image.audit(self.live_journal, ram_shelf=True, **flags, **{key: True})
        for source in (self.live, self.journal):
            with self.assertRaises(ValueError):
                image.audit(source, ram_shelf=True, **flags)
        for simple in (dict(high=True, store=True), dict(flags, live_journal=False, store=False)):
            with self.assertRaises(ValueError):
                image.audit(self.live_journal, ram_shelf=True, **simple)

    def test_live_power_requires_exact_profile(self):
        flags = dict(POWER, ram_shelf=True)
        result = image.audit(self.live_power, **flags)
        self.assertEqual(result["profile"], "sim-live-power")
        self.assertEqual(result["features"][-2:], ["sim-live-journal", "sim-live-power"])
        self.assertIn("bellatrix-power", result["features"])
        self.assertIs(result["hardware_ready"], False)
        with self.assertRaises(ValueError):
            boot_fit.flatten(self.live_power)
        for flag in flags:
            with self.subTest(missing=flag), self.assertRaises(ValueError):
                image.audit(self.live_power, **dict(flags, **{flag: False}))
        for flag in ("usb", "translated", "cable"):
            with self.subTest(extra=flag), self.assertRaises(ValueError):
                image.audit(self.live_power, **flags, **{flag: True})
        for bad in (1, "yes", None):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                image.audit(self.live_power, **dict(flags, live_power=bad))
        for previous in (self.live_journal, self.low_power):
            with self.assertRaises(ValueError):
                image.audit(previous, **flags)
        with self.assertRaises(ValueError):
            image.audit(self.live_power, ram_shelf=True, bellatrix=True, power=True)
        with self.assertRaises(ValueError):
            image.audit(self.live_power, **dict(flags, power=False, live_power=False))

    def test_live_power_dma_evidence(self):
        flags = dict(POWER, ram_shelf=True)
        segments = image.audit(self.live_power, **flags)["segments"]
        self.assertIn(b"ZJRNv1!!ZPWRv1!!ZERO-PMIC-RO", self.live_power)
        words = struct.unpack("<6I", image.LIVE_POWER_WORDS)
        self.assertEqual(words[::2], (0x47a02000, 0x47a02040, 0x47a02080))
        self.assertEqual(words[1::2], tuple(0xffffffff ^ x for x in words[::2]))
        for token in (image.LIVE_POWER_MARKER, image.LIVE_POWER_WORDS, b"ZERO-PMIC-RO", image.POWER_REPORT):
            self.assertEqual(self.live_power.count(token), 1)
            erased = self.live_power.replace(token, bytes(len(token)))
            with self.assertRaises(ValueError):
                image.audit(erased, **flags)
            for data in ((erased,) if token == image.POWER_REPORT else (self.live_power, erased)):
                changed = bytearray(data)
                pos = segments[0]["offset"] + 128
                changed[pos:pos+len(token)] = token
                with self.assertRaises(ValueError):
                    image.audit(changed, **flags)
        low = struct.pack("<6I", *(x for p in (0x41a02000, 0x41a02040, 0x41a02080)
                                  for x in (p, 0xffffffff ^ p)))
        with self.assertRaisesRegex(ValueError, "live power"):
            image.audit(self.live_power.replace(image.LIVE_POWER_WORDS, low), **flags)
        # Removing the two adjacent tags cannot downgrade the binary.
        old = b"ZPWRv1!!ZERO-PMIC-RO"
        cleared = self.live_power.replace(old, bytes(len(old)))
        words = image.LIVE_POWER_WORDS
        for data in (cleared, cleared.replace(words, bytes(len(words)))):
            with self.assertRaisesRegex(ValueError, "live power"):
                image.audit(data, **dict(flags, power=False, live_power=False))

    def test_live_power_slot_and_pmic_route(self):
        def check(dtb, iomem=IOMEM):
            return ram_map.validate(dtb, self.live_power, self.size, iomem=iomem, **POWER)
        result = check(power_tree())
        self.assertEqual(result["stock_linux"]["kernel_overlaps"], [])
        self.assertIs(result["hardware_ready"], False)
        dma = result["live_power"]
        self.assertEqual((dma["page_start"], dma["page_end"]), (0x47a02000, 0x47a03000))
        self.assertEqual((dma["tx"], dma["rx"], dma["owner"]), (0x47a02000, 0x47a02040, 0x47a02080))
        self.assertEqual((dma["pmic"]["address"], dma["pmic"]["dma_base"]), (0x4b, 0x11000100))
        for start in (0x47a02000, 0x47a02fff):
            with self.assertRaises(ValueError):
                check(power_tree(reserve=f"/memreserve/ {start:#x} 1;"))
            with self.assertRaises(ValueError):
                check(power_tree(), named(start, start))
        for wrong in (self.dtb, power_tree(PMIC_SOURCE.replace("0x11000100", "0x11000180")),
                      power_tree(PMIC_SOURCE.replace("0x4b", "0x4a"))):
            with self.assertRaises(ValueError):
                check(wrong)
        for bad in ((0x47a01000, 0x47a02040, 0x47a02080), (0x47a02000, 0x47a02040, 0x47a02040)):
            with patch.object(image, "LIVE_POWER_ADDRESSES", bad), self.assertRaisesRegex(ValueError, "PMIC DMA"):
                check(power_tree())

    def test_live_journal_tags_and_independent_evidence(self):
        flags = dict(ram_shelf=True, high=True, store=True, bellatrix=True, stock_return=True,
                     boot_watch=True, live_watch=True, live_journal=True)
        segments = image.audit(self.live_journal, **flags)["segments"]
        self.assertIn(image.HIGH_MARKER + image.STORE_MARKER + image.MDP_MARKER, self.live_journal)
        self.assertIn(image.LIVE_WATCH_MARKER + b"ZJRNv1!!", self.live_journal)
        self.assertIn(image.LIVE_JOURNAL_MESSAGE, self.live_journal)
        self.assertIn(image.LIVE_JOURNAL_WARNING, self.live_journal)
        self.assertIn(image.LIVE_JOURNAL_WARNING, self.live_power)
        with self.assertRaisesRegex(ValueError, "live journal"):
            image.audit(self.live_power.replace(image.LIVE_JOURNAL_WARNING, bytes(len(image.LIVE_JOURNAL_WARNING))),
                        ram_shelf=True, **POWER)
        self.assertNotIn(b"progress from this session will be lost", self.live_journal)
        self.assertIn(b"progress from this session will be lost", self.live)
        erased = self.journal.replace(image.STORE_MARKER, bytes(len(image.STORE_MARKER)))
        with self.assertRaisesRegex(ValueError, "journal marker"):
            image.audit(erased, ram_shelf=True, high=True)
        for part in (image.LIVE_JOURNAL_MARKER, image.STORE_MARKER, image.LIVE_JOURNAL_MESSAGE,
                     image.LIVE_JOURNAL_WARNING, image.STORE_CONFIRMATION):
            erased = self.live_journal.replace(part, bytes(len(part)))
            with self.subTest(missing=part), self.assertRaises(ValueError):
                image.audit(erased, **flags)
            for index in (0, 1):
                if index == 1 and part not in (image.LIVE_JOURNAL_MARKER, image.STORE_MARKER):
                    continue  # Only feature tags have a fixed position in .rodata.
                moved = bytearray(erased)
                start = segments[index]["offset"] + 128
                moved[start:start+len(part)] = part
                with self.subTest(moved=part, segment=index), self.assertRaises(ValueError):
                    image.audit(moved, **flags)
        for part in (image.LIVE_JOURNAL_MARKER, image.STORE_MARKER):
            duplicate = bytearray(self.live_journal)
            duplicate[512:512+len(part)] = part
            with self.subTest(duplicated=part), self.assertRaises(ValueError):
                image.audit(duplicate, **flags)

    def test_high_mdp_protects_entire_output_and_later_driver_stacks(self):
        def layout(dtb=self.dtb, iomem=IOMEM):
            return ram_map.validate(dtb, self.mdp, self.size, iomem=iomem, high=True, bellatrix=True)

        result = layout()
        self.assertIn(dict(start=0x47400000, end=0x47800000, name="MDP output and padding"),
                      result["work"])
        self.assertEqual(result["work"][-1]["end"], 0x47e00000)
        self.assertEqual(result["stock_linux"]["kernel_overlaps"], [])
        self.assertEqual(result["hwtcon_private"],
                         dict(start=0x44d00000, end=0x44d00000 + 2 * 1272 * 1696))
        with self.assertRaises(ValueError):
            layout(iomem=None)
        for addr in (0x47400000, 0x477fffff, 0x47800000, 0x47dfffff):
            with self.subTest(addr=hex(addr), source="iomem"), self.assertRaises(ValueError):
                layout(iomem=named(addr, addr))
            for dtb in (tree(reserve=f"/memreserve/ {addr:#x} 1;"),
                        tree(extra=f"x {{ reg = <0 {addr:#x} 0 1>; }};")):
                with self.subTest(addr=hex(addr), source="dtb"), self.assertRaises(ValueError):
                    layout(dtb)
        layout(tree(reserve="/memreserve/ 0x41400000 0x400000;"))
        layout(tree(reserve="/memreserve/ 0x47e00000 1;"), named(0x47e00000, 0x47e00000))

    def test_marker_must_be_unique_and_in_rodata(self):
        marker = b"ZERO-HIGH-RAM"
        missing = self.high.replace(marker, bytes(len(marker)))
        for source, high, where in ((missing, True, 0), (missing, True, 1),
                                    (self.high, True, 0), (self.low, False, 0)):
            segments = image.audit(self.high if high else self.low, ram_shelf=True, high=high)["segments"]
            offset = segments[where]["offset"] + 128
            changed = bytearray(source)
            changed[offset:offset + len(marker)] = marker
            with self.subTest(high=high, where=where), self.assertRaisesRegex(ValueError, "High RAM marker"):
                image.audit(changed, ram_shelf=True, high=high)
        with self.assertRaisesRegex(ValueError, "High RAM marker"):
            image.audit(missing, ram_shelf=True, high=True)

    def test_loads_checked_independently_of_entry(self):
        # A changed entry alone cannot promote the ordinary reader.
        bad = bytearray(self.low)
        struct.pack_into("<I", bad, 24, 0x46008000)
        with self.assertRaisesRegex(ValueError, "PT_LOAD"):
            image.audit(bad, ram_shelf=True, high=True)
        bad = bytearray(self.high)
        bss = image.audit(bad, ram_shelf=True, high=True)["segments"][-1]
        memsz = image.ELF.size + bss["index"] * image.PH.size + 20
        struct.pack_into("<I", bad, memsz, 0x462fffc1 - bss["start"])
        with self.assertRaisesRegex(ValueError, "fault record"):
            image.audit(bad, ram_shelf=True, high=True)

    def test_layout_keeps_tree_and_shelf_fixed(self):
        report = self.check()
        self.assertFalse(report["hardware_ready"])
        self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
        self.assertEqual(report["stock_linux"]["shelf_named_overlaps"], [])
        self.assertEqual(report["work"], [dict(start=a + 0x06000000, end=b + 0x06000000, name=name)
                                          for a, b, name in ram_map.WORK])
        self.assertEqual(report["dtb"]["start"], 0x44000000)
        self.assertEqual(report["shelf"]["start"], 0x48000000)
        self.assertEqual(report["shelf"]["end"], 0x49000000)
        self.assertEqual(report["retained"], dict(start=0x49800000, end=0x49808000, size=32768))
        low = ram_map.validate(tree(reserve="/memreserve/ 0x49800000 0x8000;"),
                               self.low, self.size, iomem=IOMEM)
        self.assertNotIn("retained", low)
        # An extra reservation inside the old image window no longer conflicts.
        self.check(tree(reserve="/memreserve/ 0x40008000 0x1000;"))

    def test_protected_windows_include_gaps_and_end_bytes(self):
        for addr in (0x44000000, 0x4407ffff, 0x46000000, 0x46007fff, 0x462fffc0,
                     0x46800000, 0x47000000, 0x47400000, 0x477fffff, 0x47dfffff,
                     0x48000000, 0x48ffffff, 0x49800000, 0x49807fff):
            with self.subTest(addr=hex(addr), source="iomem"), self.assertRaises(ValueError):
                self.check(iomem=named(addr, addr))
            for dtb in (tree(reserve=f"/memreserve/ {addr:#x} 1;"),
                        tree(extra=f"x {{ reg = <0 {addr:#x} 0 1>; }};")):
                with self.subTest(addr=hex(addr), source="dtb"), self.assertRaises(ValueError):
                    self.check(dtb)
        for addr in (0x43ffffff, 0x45ffffff, 0x47e00000, 0x47ffffff, 0x49000000,
                     0x497fffff, 0x49808000):
            self.check(tree(reserve=f"/memreserve/ {addr:#x} 1;"), iomem=named(addr, addr))
        with self.assertRaises(ValueError):
            self.check(iomem=named(0x45ffffff, 0x46000000))

    def test_saved_resource_map_required(self):
        for iomem in (None, "", b"", IOMEM[:-5], IOMEM + IOMEM,
                      IOMEM.replace("40008000", "40008001"),
                      IOMEM.replace("Kernel data", "unrecognized"),
                      IOMEM + "  45600000-45600010 : outside parent\n"):
            with self.assertRaises(ValueError):
                self.check(iomem=iomem)

    def test_offline_commands(self):
        def command(module, *args, status=0):
            implicit = {"--sim-stock-return", "--sim-toprgu", "--sim-boot-watch", "--sim-live-watch"}
            profile = [] if implicit.intersection(args) else ["--high-ram"]
            result = subprocess.run([sys.executable, "-m", "qemu." + module, *profile, *args],
                                    cwd=BASE, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, status, result.stderr)
            if not status:
                return json.loads(result.stdout)
            return result.stderr

        identity = command("native_image", self.path, "--json")
        self.assertEqual(identity["profile"], "high-ram")
        self.assertFalse(identity["hardware_ready"])
        command("native_image", self.path, "--bellatrix", status=2)
        with tempfile.TemporaryDirectory() as tmp:
            tree, resources = Path(tmp) / "fixture.dtb", Path(tmp) / "iomem"
            tree.write_bytes(self.dtb)
            resources.write_text(IOMEM)
            args = ("--elf", self.path, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            report = command("ram_map", *args, "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
            self.assertFalse(report["hardware_ready"])
            mdp = Path(tmp) / "mdp.elf"
            mdp.write_bytes(self.mdp)
            identity = command("native_image", mdp, "--bellatrix", "--json")
            self.assertEqual(identity["profile"], "high-ram-mdp")
            report = command("ram_map", "--bellatrix", "--elf", mdp, "--dtb", tree,
                             "--shelf-size", str(self.size), "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
            guest = Path(tmp) / "return.elf"
            guest.write_bytes(self.returning)
            identity = command("native_image", guest, "--sim-stock-return", "--json")
            self.assertEqual(identity["profile"], "sim-stock-return")
            command("native_image", guest, "--bellatrix", status=2)
            command("native_image", mdp, "--sim-stock-return", status=2)
            args = ("--sim-stock-return", "--elf", guest, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            self.assertEqual(command("ram_map", *args, "--iomem", resources)["segments"],
                             identity["segments"])
            inherited = Path(tmp) / "inherited.elf"
            inherited.write_bytes(self.toprgu)
            identity = command("native_image", inherited, "--sim-toprgu", "--json")
            self.assertEqual(identity["profile"], "sim-toprgu")
            command("native_image", inherited, "--sim-stock-return", status=2)
            command("native_image", guest, "--sim-toprgu", status=2)
            args = ("--sim-toprgu", "--elf", inherited, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            report = command("ram_map", *args, "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["toprgu"]["start"], 0x46000200)
            command("ram_map", *args, "--iomem", resources, "--sim-boot-watch", status=2)
            watch = Path(tmp) / "watch.elf"
            watch.write_bytes(self.watch)
            identity = command("native_image", watch, "--sim-boot-watch", "--json")
            self.assertEqual(identity["profile"], "sim-boot-watch")
            command("native_image", watch, "--sim-stock-return", status=2)
            command("native_image", guest, "--sim-boot-watch", status=2)
            args = ("--sim-boot-watch", "--elf", watch, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            self.assertEqual(command("ram_map", *args, "--iomem", resources)["segments"],
                             identity["segments"])
            live = Path(tmp) / "live.elf"
            live.write_bytes(self.live)
            identity = command("native_image", live, "--sim-live-watch", "--json")
            self.assertEqual(identity["profile"], "sim-live-watch")
            command("native_image", live, "--sim-boot-watch", status=2)
            command("native_image", watch, "--sim-live-watch", status=2)
            args = ("--sim-live-watch", "--elf", live, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            report = command("ram_map", *args, "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["live_watch"]["heartbeat_start"], 0x46400220)
            combined = Path(tmp) / "live-journal.elf"
            combined.write_bytes(self.live_journal)
            identity = command("native_image", combined, "--sim-live-journal", "--json")
            self.assertEqual(identity["profile"], "sim-live-journal")
            command("native_image", combined, "--sim-live-watch", "--sim-journal", status=2)
            command("native_image", live, "--sim-live-journal", status=2)
            args = ("--sim-live-journal", "--elf", combined, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            report = command("ram_map", *args, "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["live_watch"]["heartbeat_start"], 0x46400220)
            self.assertIs(report["hardware_ready"], False)

            powered = Path(tmp) / "live-power.elf"
            powered.write_bytes(self.live_power)
            tree.write_bytes(power_tree())
            identity = command("native_image", powered, "--sim-live-power", "--json")
            self.assertEqual(identity["profile"], "sim-live-power")
            command("native_image", powered, "--sim-live-journal", "--bellatrix-power", status=2)
            command("native_image", combined, "--sim-live-power", status=2)
            args = ("--sim-live-power", "--elf", powered, "--dtb", tree, "--shelf-size", str(self.size))
            self.assertIn("requires --iomem", command("ram_map", *args, status=2))
            report = command("ram_map", *args, "--iomem", resources)
            self.assertEqual(report["segments"], identity["segments"])
            self.assertEqual(report["live_power"]["tx"], 0x47a02000)
            self.assertIs(report["hardware_ready"], False)

    def test_capture_if_present(self):
        saved = BASE.parent / "pw7-diagnostics/live"
        dtb, iomem = saved / "hardware.dtb", saved / "iomem.txt"
        if not dtb.is_file() or not iomem.is_file():
            self.skipTest("Private saved capture unavailable")
        powered = ram_map.validate(dtb.read_bytes(), self.live_power, self.size, iomem=iomem.read_text(), **POWER)
        self.assertEqual(powered["live_power"]["pmic"]["address"], 0x4b)
        self.assertEqual(powered["stock_linux"]["kernel_overlaps"], [])
        self.assertIs(powered["hardware_ready"], False)
        report = self.check(dtb.read_bytes(), iomem.read_text())
        self.assertEqual(report["dtb"]["shortfall"], 128)
        self.assertEqual(report["stock_linux"]["kernel_overlaps"], [])
        self.assertFalse(report["hardware_ready"])
        mdp = ram_map.validate(dtb.read_bytes(), self.mdp, self.size, iomem=iomem.read_text(),
                               high=True, bellatrix=True)
        self.assertEqual(mdp["dtb"], report["dtb"])
        self.assertEqual(mdp["stock_linux"]["kernel_overlaps"], [])
        self.assertFalse(mdp["hardware_ready"])


if __name__ == "__main__":
    unittest.main()
