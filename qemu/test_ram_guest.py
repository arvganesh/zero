"""Headless native ARM32 tests with a synthetic tree and no card or private files."""
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import handoff_trial, native_image, ram_map, ram_shelf
from qemu.test_native_faults import DTS, records


@unittest.skipUnless(sys.platform == "darwin", "Mac QEMU and native font atlas required")
class RamGuest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        atlas, _ = amaro.room.fonts(amaro.OUT)
        tmp = tempfile.TemporaryDirectory(dir=amaro.OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.dtb = cls.root / "synthetic.dtb"
        cls.tree(DTS)
        cls.args = amaro.build(True, dtb=cls.dtb, atlas=atlas, book=True, ram_shelf=True)
        cls.identity = native_image.audit_file(amaro.OUT / "ram-arm32.elf", ram_shelf=True)

    @classmethod
    def tree(cls, text):
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", cls.dtb],
                       input=text.encode(), check=True)

    def guest(self, payload, keys=b"rq"):
        # Supply deliberately malformed fixtures straight to the test
        # guest. Production attach() requires the full captured AO5 tree.
        args = self.args + ["-display", "none", "-serial", "stdio"]
        for opt in ("-drive", "-blockdev", "-bios", "-initrd"):
            self.assertNotIn(opt, args)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            if payload is not None:
                path = Path(tmp) / "fixture.bin"
                path.write_bytes(payload)
                path.chmod(0o400)
                name = str(path.absolute()).replace(",", ",,")
                args += ["-device", f"loader,file={name},addr={ram_map.SHELF_START:#x},force-raw=on"]
            result = subprocess.run(args, input=keys, capture_output=True, check=True, timeout=15)
            if payload is not None:
                self.assertEqual(path.read_bytes(), payload)
        self.assertNotIn(b"eMMC", result.stdout)
        return result.stdout

    def test_reader_and_read_only_mapping(self):
        self.assertEqual(self.identity["feature_mask"], 0x8f)
        data = records()
        log = self.guest(ram_shelf.pack(data))
        # This line can only be emitted after switch32.S has checked the
        # reader's load/write permissions across all eight RAM blocks, the
        # two adjacent guard pages and the hash task's lack of access.
        self.assertIn(b"PASS EL0 translation checks", log)
        self.assertIn(f"PASS RAM shelf records={len(data)}\n".encode(), log)
        self.assertIn(b"ROOM Home page=1 ", log)
        self.assertIn(b"ROOM Read page=1 ", log)
        self.assertTrue(log.endswith(b"DONE micro\n"), log)

    def test_scheduler_interrupt_transitions(self):
        # Observe real timer and GIC writes without instrumenting dispatch.
        trace = self.root / "interrupts"
        self.args = self.args + ["-trace", "enable=gicv3_dist_write",
                                 "-trace", "enable=arm_gt_*,file=" + str(trace).replace(",", ",,")]
        log = self.guest(ram_shelf.pack(records()))
        self.assertIn(b"ROOM Read page=1 ", log)
        writes = trace.read_bytes()
        # The boot self-test enables then disables CNTV_CTL. Subsequent
        # preemptions and waits should only change control on transitions.
        controls = re.findall(rb"gt_ctl_write: timer 1 value 0x([0-9a-f]+)", writes)
        self.assertGreater(len(controls), 2)
        self.assertEqual(controls, [b"1", b"0"] * (len(controls) // 2))
        # NEVER is an internal sentinel, not a deadline to program.
        self.assertIn(b"gt_cval_write: timer 1 value ", writes)
        self.assertNotIn(b"gt_cval_write: timer 1 value 0xffffffffffffffff", writes)
        # Frame and LUT release (215, 216) share distributor bank 6.
        # They must be armed and disarmed together in one write each.
        for offset in (b"118", b"198"):
            self.assertIn(b"offset 0x" + offset + b" data 0x1800000 ", writes)

    def test_largest_shelf(self):
        data = records()
        # Extend the final text layout before the eight cover strips. The
        # CRC check must consume all records, including the last RAM block.
        extra = ram_shelf.MAX_RECORDS - len(data)
        data[-8:-8] = [data[-9]] * extra
        for i, at, value in [(0, 12, len(data)), (1, 16, 1 + extra)]:
            record = bytearray(data[i][1])
            struct.pack_into("<H", record, at, value)
            data[i] = 0, bytes(record)
        log = self.guest(ram_shelf.pack(data))
        self.assertIn(b"PASS RAM shelf records=2047\n", log)
        self.assertIn(b"ROOM Read page=1 ", log)

    def test_malformed_shelves_retry_and_quit(self):
        for problem in ("missing", "magic", "count", "length", "reserved", "crc", "marker", "truncated"):
            with self.subTest(problem=problem):
                payload = ram_shelf.pack(records())
                if problem == "missing":
                    payload = None
                elif problem == "magic":
                    payload[0] ^= 1
                elif problem == "count":
                    struct.pack_into("<I", payload, 8, 0xffffffff)
                elif problem == "length":
                    payload[12] ^= 1
                elif problem == "reserved":
                    payload[20] = 1
                elif problem == "crc":
                    payload[-2] ^= 1
                elif problem == "marker":
                    payload[-1] = 0
                    crc = zlib.crc32(memoryview(payload)[ram_shelf.HEADER:])
                    struct.pack_into("<I", payload, 16, crc)
                elif problem == "truncated":
                    del payload[-512:]
                log = self.guest(payload)
                self.assertEqual(log.count(b"ERROR RAM volume\n"), 2, log)
                self.assertNotIn(b"PASS RAM shelf", log)
                self.assertNotIn(b"ROOM ", log)
                self.assertNotIn(b"INKSAVE1 ", log)
                self.assertTrue(log.endswith(b"DONE micro\n"), log)

    def test_usb_guest_rejects_misrouted_or_reserved_resources(self):
        # A rejected Bellatrix profile can run its entry checks on amaro32
        # because the failure must occur before the first device access.
        atlas, _ = amaro.room.fonts(amaro.OUT)
        kernel = amaro.compile_micro("bellatrix-usb", atlas=atlas, offline=True)
        elf = self.root / "usb.elf"
        elf.write_bytes(kernel)
        info = native_image.audit(kernel, ram_shelf=True, bellatrix=True, usb=True)
        args = (self.args[:-4] + ram_shelf._loader(elf) +
                ram_shelf._loader(self.dtb, ram_map.DTB))
        usb = """
            usb@11211000 {
                compatible = "mediatek,mtu3";
                reg = <0 0x11211000 0 0x2dff 0 0x11213e00 0 0x100>;
                interrupts = <0 16 8>;
                status = "okay";
                dr_mode = "otg";
            };
        """
        cases = {"missing": "", "mac": usb.replace("0x11211000", "0x11212000"),
                 "ippc": usb.replace("0x11213e00", "0x11213f00"),
                 "spi": usb.replace("16 8", "17 8"),
                 "mode": usb.replace("otg", "host"),
                 "disabled": usb.replace("okay", "disabled"),
                 "dma": usb, "append_start": usb, "append_end": usb}
        for name, fragment in cases.items():
            with self.subTest(name=name):
                text = DTS.replace("    psci {", fragment + "    psci {")
                reservations = {"dma":0x4200f000, "append_start":0x4a000000, "append_end":0x4afff000}
                if name in reservations:
                    text = text.replace("/dts-v1/;", f"/dts-v1/;\n/memreserve/ {reservations[name]:#x} 4096;")
                try:
                    self.tree(text)
                    handoff_trial.observe(args, 7, info["segments"][-1])
                finally:
                    self.tree(DTS)

    def test_reservations_cover_the_entire_window(self):
        # The loader reserves the complete mapping even for a tiny book.
        # A conflicting DTB must stop the guest before it starts a task.
        start, end = ram_map.SHELF_START, ram_map.SHELF_START + ram_map.SHELF_SIZE
        for base in (start - 4096, start, end - 4096, end):
            with self.subTest(base=hex(base)):
                try:
                    self.tree(DTS.replace("/dts-v1/;", f"/dts-v1/;\n/memreserve/ {base:#x} 4096;"))
                    if start <= base < end:
                        handoff_trial.observe(self.args, 7, self.identity["segments"][-1])
                    else:
                        log = self.guest(ram_shelf.pack(records()), keys=b"q")
                        self.assertIn(b"ROOM Home page=1 ", log)
                finally:
                    self.tree(DTS)


if __name__ == "__main__":
    unittest.main()
