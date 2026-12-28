"""Negative controls for the Amaro first-page and DMA comparison."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from . import build_msdc as builder, build_watch, msdc_trace as trace, msdc_trial as trial
from .test_stock_geometry import io
from .test_toprgu_return import alter


class Access(unittest.TestCase):
    def setUp(self):
        page = bytearray(4096)
        for pos, length in [(0, 224), (224, 24), (248, 4096-248)]:
            struct.pack_into("<IHBB4s", page, pos, 29620, length, 4, 0, b"book")
        self.page = bytes(page)
        self.start = trace.stock.P8.start
        self.begin = f"zero_p8 cmd 18 {self.start} 4096\n".encode()
        self.read = io(self.start, 4096)
        self.dma = (f"zero_p8 dma {self.start} {trace.RAM} 4096 1 "
                    f"{hashlib.sha256(self.page).hexdigest()}\n").encode()
        self.invalid = (b"Invalid read at addr 0x14, size 2, region 'mt8113.hwtcon.cfa-mailbox', "
                        b"reason: invalid size (min:4 max:4)\n")
        self.end = trace.warm.STOP

    def parse(self, raw):
        return trace.audit(raw, lambda off, size: self.page[off:off+size])

    def test_narrow_read_not_proved_by_immediate_word_readback(self):
        stats, clean = self.parse(self.begin + self.read + self.dma + self.invalid*2 + self.end)
        self.assertEqual(clean, self.read + self.end)
        self.assertEqual(stats["page_zero"], [0])
        self.assertEqual(stats["rejected_fields"],
                         [dict(block=0, offset=228, width=2, directory_value=24, count=2)])
        self.assertTrue(stats["immediate_readback_matches"])
        with self.assertRaises(RuntimeError):
            trial._check_reads(stats, False)
        trial._check_reads(stats, True)

    def test_one_to_one_complete_reads_and_no_writes(self):
        cmd, read, dma, end = self.begin, self.read, self.dma, self.end
        for raw in [cmd+dma, read+dma, cmd+read, cmd+read*2+dma, cmd+read+dma*2, cmd*2+read+dma,
                    cmd+io(self.start, 4096, write=True)+dma, cmd+io(self.start+512,4096)+dma,
                    cmd+read+dma.replace(b" 1 ", b" 0 "), cmd+read+dma.replace(b"1073741824", b"1073741823"),
                    cmd+read+dma[:-2]+b"ff\n", cmd+read+dma+self.invalid.replace(b"0x14", b"0x20"),
                    self.invalid+cmd+read+dma, cmd+read+dma+end, cmd+read+dma+cmd,
                    cmd+read+dma+io(self.start-512, 1024, write=True)]:
            with self.subTest(raw=raw[-60:]), self.assertRaises(RuntimeError):
                self.parse(raw+end)
        with self.assertRaises(RuntimeError):
            trace.audit(cmd+read+dma+end, lambda off, size: bytes(size))

    def test_pending_command_cannot_hide_data_at_stop(self):
        active = self.begin+self.read+self.dma+self.end
        reads, _ = self.parse(active+self.begin)
        self.assertEqual((reads["commands"], reads["segments"], reads["pending_bytes_at_pause"]), (1,1,4096))
        for bad in (self.begin*2, self.begin+self.read, self.read, self.dma, self.begin[:-1]):
            with self.assertRaises(RuntimeError):
                self.parse(active+bad)

    def test_report(self):
        doc = json.loads((Path(__file__).resolve().parents[1] / "docs/msdc-trial.json").read_bytes())
        trial.check_result(doc)
        for field, wrong in [
            ("recovery", "verified"), ("hardware_ready", True), ("verified_backup_bytes", 1),
            ("legacy.control.first.length", 24), ("corrected.control.first.name_length", 0),
            ("corrected.control.neighbor.in_ram", False), ("corrected.early.1.outcome", "stalled"),
            ("corrected.early.2.system_writes", 1), ("corrected.early.0.immediate_readback_matches", False),
            ("corrected.late.boot.sys99", False), ("corrected.late.segments", 0),
            ("reader_returns.cases.confirmed.result.host_resets", 1),
            ("reader_returns.cases.expired.reads.dma_matches_archive", False),
            ("reader_returns.cases.expired.result.reader_io.guest_block_writes", 1)]:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                trial.check_result(alter(doc, field, wrong))


class Builder(unittest.TestCase):
    def test_legacy_changes_only_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board = root / "src" / build_watch.BOARD
            board.parent.mkdir(parents=True)
            board.write_text("before\n"+build_watch.MONOCHROME+"\nafter")
            with patch.object(builder, "prepare", return_value=root/"build"):
                builder.legacy(root,root)
                self.assertEqual(board.read_text(), "before\n"+build_watch.MAILBOX+"\nafter")
                with self.assertRaises(ValueError):
                    builder.legacy(root,root)
