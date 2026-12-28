"""Offline controls for TOPRGU liveness, disk accounting and startup scope."""
import copy
import json
import unittest

from . import toprgu_return as trial, toprgu_trace as trace
from .test_stock_geometry import START, io


def alter(report, path, value):
    root = row = copy.deepcopy(report)
    *parts, last = path.split(".")
    for part in parts:
        row = row[int(part) if isinstance(row, list) else part]
    row[last] = value
    return root


class Countdown(unittest.TestCase):
    def test_report(self):
        doc = json.loads((trial.ROOT / "docs/toprgu-return.json").read_bytes())
        trial.check_result(doc)
        for path, value in (
            ("hardware_ready", True), ("hardware_expiry_verified", True), ("recovery", "passed"),
            ("home_verified", True), ("verified_backup_bytes", 1),
            ("cases.confirmed.initial.due", 1), ("cases.expired.expiry_ns", 5999999999),
            ("cases.expired.boots.0.library_blocks_read.libnih", False),
            ("cases.confirmed.boots.0.library_blocks_read.libdbus", False),
            ("cases.confirmed.watchdogs", 1), ("cases.confirmed.host_resets", 1),
            ("cases.expired.reader_io.guest_block_writes", 1), ("cases.expired.base_unchanged", False),
            ("cases.control.boots.1.pdata_created", True), ("cases.control.boots.0.version_created", False),
            ("cases.control.boots.1.final.trim_commands", 50), ("cases.control.boots.1.final.due", 0),
            ("cases.control.boots.1.hardware_tree.status_changes", 0), ("cases.control.boots.0.sys99", False),
            ("cases.expired.boots.0.late.7.discard.unique_bytes", 0),
            ("cases.confirmed.boots.0.late.9.discard.requests", 6),
            ("cases.control.boots.1.final.now", 1), ("cases.expired.boots.0.worker_us", [16000000]*2),
            ("cases.control.boots.0.reload_ns", [0, 0, 0]),
            ("cases.control.boots.1.early.overlay_write_partitions", [5, 7, 9, 10]),
        ):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                trial.check_result(alter(doc, path, value))

    def test_timestamped_reloads(self):
        second = trace.SECOND
        rec = [(b"write", 1, i * second, 8, 0x1971, (i+31)*second) for i in (16, 32)]
        sample = {"mounted": dict(now=5*second, due=31*second), "final": dict(now=41*second, due=63*second)}
        trace._profile(rec, 1, sample, True)
        for i, bad in enumerate((b"read", 2, 0, 4, 0x1970, 46*second)):
            wrong = list(rec[0])
            wrong[i] = bad
            with self.subTest(field=i), self.assertRaises(RuntimeError):
                trace._profile([tuple(wrong), rec[1]], 1, sample, True)
        with self.assertRaises(RuntimeError):
            trace._profile(rec, 1, {**sample, "mounted":dict(now=second, due=16*second)}, True)
        with self.assertRaises(RuntimeError):
            trace._registers(b"zero_rgu rejected 1 1000 8 123 0\n")

    def test_extra_console_failures_count_after_mount(self):
        wd = trace.wdt
        pre = (START.replace(b"8.00 MiB", b"4.00 MiB")
               + f"[  0.600000] {wd._KICK}\n[  0.600010] {wd._START}\n".encode()
               + f"[  0.600020] {wd._KICK}\n[  0.600030] {wd._ENABLED}\n".encode()
               + trace.stock.LOOP + b"\n" + trace.stock.MOUNT + b"\n")
        post = (b"ramoops: healthy\nfilesystems_pdata:mountpdata:success mounting persistent partition\n"
                b"EXT4-fs (mmcblk0p5): mounted filesystem\nEXT4-fs (mmcblk0p9): mounted filesystem\n"
                b"varlocal mount succeeded\n" + trace.stock.LOOP + b"\n"
                + f"[ 16.100020] {wd._KICK}\n[ 31.600020] {wd._KICK}\n".encode())
        def parse(data):
            return trace._uart(pre + data, len(pre), "control", True)[1]
        self.assertEqual(parse(post)["worker_us"], [15500000]*2)
        extended = post + f"[ 47.100020] {wd._KICK}\n[ 62.600020] {wd._KICK}\n".encode()
        self.assertEqual(trace._uart(pre+extended, len(pre), "control", True, extended=True)[1]["worker_us"],
                         [15500000]*4)
        with self.assertRaises(RuntimeError):
            parse(extended)
        with self.assertRaises(RuntimeError):
            trace._uart(pre+post, len(pre), "control", True, extended=True)
        for line in (b"Oops: fatal exception", b"watchdog0: watchdog did not stop!",
                     b"mtk-wdt 10007000.toprgu: failed to start watchdog", b"Kernel panic",
                     b"EXT4-fs error (device mmcblk0p9)", b"EXT4-fs error (device dm-0): ext4_readdir",
                     b"/bin/sh: error while loading shared libraries: libstdc++.so.6",
                     b"kinit: /sbin/init: No such file or directory", b"ROOM Home", b"Linux version "):
            with self.subTest(line=line), self.assertRaises(RuntimeError):
                parse(post + line)
        with self.assertRaises(RuntimeError):
            parse(post.replace(b"31.600020", b"16.100020"))

    def test_library_block_witnesses(self):
        records = []
        for block in trace.LIBRARIES.values():
            pos = trace.stock.P8.start + block * 4096
            for wrong in (io(pos, 512), io(pos, 4096, write=True), io(pos+4096, 4096)):
                self.assertFalse(any(trace._library_reads(wrong).values()))
            records.append(io(pos-512, 4608))
        self.assertTrue(all(trace._library_reads(b"".join(records)).values()))

    def test_discard_is_not_an_ordinary_write(self):
        part = trace.PARTS[7]
        def trim(addr):
            return io(addr, count=4096, write=True).replace(b"flags 0x0", b"flags 0x6")
        card = b"0x1", b"0x5"
        raw = trim(part.start) * 2 + trim(part.start + 2048)
        result = trace._requests(raw, card)["7"]
        self.assertEqual(result["discard"], dict(requests=3, total_bytes=12288, unique_bytes=6144))
        self.assertEqual(result["write"]["requests"], 0)
        for row in (io(part.start, write=True), trim(part.end-512), trim(0), trim(trace.PARTS[1].start),
                    io(part.start, handle=2), io(part.start).replace(b"flags 0x0", b"flags 0x6")):
            with self.subTest(row=row), self.assertRaises(RuntimeError):
                trace._requests(row, card)


class Build(unittest.TestCase):
    def test_inheritance_only_on_machine_reset(self):
        import hashlib
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from . import build_toprgu as builder
        header = b"    uint32_t toprgu_regs[0x1000 / sizeof(uint32_t)];"
        source = b"""static uint64_t mt8113_toprgu_read(
    return s->toprgu_regs[offset / sizeof(uint32_t)];
        (value & 0xff000000) != MT8113_WDT_MODE_KEY) {
    s->toprgu_regs[offset / sizeof(uint32_t)] = value;
    DEFINE_PROP_UINT32("num-cpus", MT8113State, num_cpus, MT8113_NUM_CPUS),
    object_property_add_uint64_ptr(obj, "usb-hid-reports",
    memset(s->toprgu_regs, 0, sizeof(s->toprgu_regs));
    mt8113_reset(DEVICE(opaque));
"""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            soc, fields = (folder / "src" / name for name in (builder.SOC, builder.HEADER))
            for item in (soc, fields):
                item.parent.mkdir(parents=True)
            soc.write_bytes(source)
            fields.write_bytes(header)
            with patch.object(builder.build_capacity, "prepare", return_value=folder / "build"), \
                    patch.object(builder, "EXPECTED", hashlib.sha256(header).hexdigest()), \
                    patch.dict(builder.build_watch.EXPECTED, {builder.SOC: hashlib.sha256(source).hexdigest()}):
                fields.write_bytes(header + b"unexpected")
                with self.assertRaises(ValueError):
                    builder.prepare(folder, folder)
                self.assertEqual(soc.read_bytes(), source)
                fields.write_bytes(header)
                builder.prepare(folder, folder)
                code = soc.read_text()
                self.assertEqual(code.count("zero_rgu_reset("), 1)
                self.assertIn("mt8113_reset(DEVICE(opaque));\n    zero_rgu_reset(MT8113(opaque));", code)
                self.assertLess(code.index("if (!zero_rgu_write"), code.index("] = value;"))
                self.assertEqual(soc.with_name("zero-toprgu.inc").read_bytes(),
                                 Path(builder.__file__).with_name("zero-toprgu.inc").read_bytes())


class StartupWait(unittest.TestCase):
    def test_reset_with_quiet_console_is_not_a_start(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import Mock, patch
        mon = object.__new__(trial.Monitor)
        mon.resets = 0
        reset = {"event": "WATCHDOG", "data": {"action": "reset"}}
        mon.command = Mock(side_effect=lambda name: mon.event(reset))
        wire = Mock(data=bytearray())
        with tempfile.TemporaryDirectory() as tmp, patch.object(trial.select, "select", return_value=([], [], [])):
            folder = Path(tmp)
            (folder / "trace").touch()
            with self.assertRaisesRegex(RuntimeError, "Unexpected watchdog event"):
                trial._boot(mon, wire, folder, None, None)
        mon.command.assert_called_once_with("query-status")
        wire.recv.assert_not_called()

    def test_partial_failure_rejected_while_waiting(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import Mock, patch
        mon = Mock()
        mon.command.return_value = {"running": True}
        wire = Mock(data=bytearray(b"/sbin/init.exe: error while loading shared libraries: libnih.so.1"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(trial.select, "select", return_value=([], [], [])):
            folder = Path(tmp)
            (folder / "trace").touch()
            with self.assertRaisesRegex(RuntimeError, "Failed stock startup"):
                trial._boot(mon, wire, folder, None, None)
        mon.command.assert_called_once_with("query-status")

    def test_running_watchdog_does_not_excuse_stalled_init(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import Mock, patch
        mon = Mock()
        mon.checkpoint.return_value = "overlay"
        mon.sample.return_value = {"now": 3 * trial.SECOND}
        mon.field.side_effect = [38 * trial.SECOND, 45 * trial.SECOND]
        wire = Mock(data=bytearray(trace.stock.MOUNT))
        wire.drain.return_value = trace.stock.MOUNT
        with tempfile.TemporaryDirectory() as tmp, patch.object(trial.select, "select", return_value=([], [], [])):
            folder = Path(tmp)
            (folder / "trace").touch()
            with self.assertRaisesRegex(RuntimeError, "stalled before sys99"):
                trial._boot(mon, wire, folder, "overlay", b"")
        self.assertEqual(mon.field.call_count, 2)
