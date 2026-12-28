"""Offline checks for the simulator-only foreground watchdog profile."""
import json
from pathlib import Path
import unittest

from . import inherited_trial as trial, inherited_check as check, native_image as image
from .test_toprgu_return import alter


def mmio(addr, value, op="write", region="mt8113.toprgu"):
    return (f"memory_region_ops_{op} cpu 0 mr 0xabcd addr 0x{addr:x} value 0x{value:x} "
            f"size 4 name '{region}'\n").encode()


def console(data):
    return b"".join(mmio(0x11002000, b, region="serial") for b in data)


class Evidence(unittest.TestCase):
    def test_grant_bounds_and_controls(self):
        start = image.RGU_SLOT
        layout = {"toprgu": dict(start=start, end=start+32, privileged_page=image.RGU_BASE)}
        pos = start - trial.high.RAM
        for name in trial.BUDGET:
            memory = bytearray(pos+40)
            trial._stage(memory, layout, name)
            slot = memory[pos:pos+32]
            self.assertEqual(memory[pos-8:pos]+memory[pos+32:], bytes(16))
            if name == "missing":
                self.assertEqual(slot, bytes(32))
            else:
                self.assertEqual(sum((a ^ b).bit_count() for a, b in zip(slot, trial.PERMIT)),
                                 int(name == "damaged"))
                with self.assertRaises(RuntimeError):
                    trial._stage(memory, layout, name)
        with self.assertRaises(RuntimeError):
            trial._stage(bytearray(pos+40), alter(layout, "toprgu.start", start+4), "healthy")

    def test_read_only_control(self):
        base = image.RGU_BASE
        reads = mmio(base, 0, "read")+mmio(base+4, 0, "read")
        prefix = console(check.START + check.HOME)
        tail = console(check.STANDBY[len(check.START+check.HOME):])
        records = [(b"read", 1, 100+i, i, 0, 0) for i in (0, 4)]
        raw = prefix+reads+tail
        self.assertEqual(check._service("off", raw, records)[0]["register_reads"], 2)
        for bad in (prefix+tail, reads+prefix+tail, raw+mmio(base+8, 0x1971),
                    raw.replace(b"size 4 name 'mt8113", b"size 2 name 'mt8113"),
                    raw.replace(b"mt8113.toprgu", b"other"), raw.replace(b"cpu 0", b"cpu -1"),
                    raw.replace(b"0x10007004", b"0x10007008")):
            with self.assertRaises(RuntimeError):
                check._service("off", bad, records)
        for name in ("missing", "damaged"):
            with self.assertRaises(RuntimeError):
                check._service(name, raw, records)

    def test_frozen_timer_trace(self):
        raw = console(check.START+check.HOME)
        records = []
        due = 6*trial.SECOND
        for now in (100, 15*trial.SECOND+100):
            for op, offset, value in (("read", 0, 0x2200006d), ("read", 4, 0xf808), ("write", 8, 0x1971)):
                raw += mmio(image.RGU_BASE+offset, value, op)
                if op == "write":
                    due = now+31*trial.SECOND
                records.append((op.encode(), 1, now, offset, value, due))
            if now == 100:
                raw += console(check.STANDBY[len(check.START+check.HOME):])
        records.append((b"expired", 1, due+300, 0, 0, due))
        self.assertEqual(check._service("frozen", raw, records)[0]["expiry_ns"], due+300)
        for i, field, wrong in ((0, 1, 2), (1, 2, 1), (0, 5, due), (2, 5, due), (2, 4, 0),
                                (3, 3, 4), (5, 0, b"read"), (6, 2, due-1), (6, 5, 0)):
            fake = [list(r) for r in records]
            fake[i][field] = wrong
            with self.subTest(i=i, field=field), self.assertRaises(RuntimeError):
                check._service("frozen", raw, list(map(tuple, fake)))

    def test_published(self):
        doc = json.loads((Path(__file__).resolve().parents[1]/"docs/inherited-trial.json").read_bytes())
        trial.check_result(doc)
        for field, wrong in (
            ("profile", "sim-stock-return"), ("hardware_ready", True), ("hardware_expiry_verified", True),
            ("home_verified", True), ("recovery", "verified"), ("verified_backup_bytes", 1),
            ("fixture_sha256", doc["reader_sha256"]), ("base_unchanged", False),
            ("cases.off.register_reads", 0), ("cases.missing.reload_ns", [20]),
            ("cases.damaged.reader_io.msdc_mmio", 1), ("cases.healthy.sleep.1.due", 1),
            ("cases.healthy.awake.0.now", 0), ("cases.healthy.reload_ns", [1, 7, 9, 12]),
            ("cases.healthy.stock.sys99", False), ("cases.healthy.host_resets", 1),
            ("cases.frozen.stall.samples", 1), ("cases.frozen.stall.frozen_ns", 8),
            ("cases.frozen.expiry_ns", 1), ("cases.frozen.watchdogs", 0),
            ("cases.display.frames", 1), ("cases.display.buffers_unchanged", False),
            ("cases.display.parked.due", 1), ("cases.display.stock.final.trim_commands", 0),
            ("cases.display.reads.system_writes", 1), ("cases.display.reads.dma_matches_archive", False)):
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                trial.check_result(alter(doc, field, wrong))
