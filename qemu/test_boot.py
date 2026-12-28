"""Integration tests for the emulator ROM, using disposable card copies."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import book_image, boot_fit, irq_trial
from qemu.inspect_ao5 import reservations


class CardBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        cls.args = amaro.build(True, book=True, rom=True)
        cls.kernel = amaro.OUT / "book-arm32.elf"
        cls.fit = boot_fit.pack(cls.kernel, amaro.LIVE_DTB)
        cls.tree = amaro.LIVE_DTB.read_bytes()

    def boot_error(self, expected, disk=None):
        disk_args = book_image.drive(disk) if disk else []
        proc = subprocess.run(self.args + disk_args + ["-display", "none", "-serial", "stdio"],
                              input=b"q", capture_output=True, check=True, timeout=10)
        self.assertEqual(proc.stdout.strip(), b"ROM ERROR " + expected)

    def test_reset_and_reboot(self):
        self.assertIn("-bios", self.args)
        for option in ("-kernel", "-dtb", "-device", "-initrd"):
            self.assertNotIn(option, self.args)
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "reader.raw"
            hashes = book_image.create(card, fit=self.fit)
            before = card.stat().st_mtime_ns
            args = [a for a in self.args if a != "-no-reboot"]
            amaro.smoke(args + book_image.drive(card), hashes=hashes, folder=Path(tmp), reset=True)
            self.assertEqual(before, card.stat().st_mtime_ns)

    def test_only_generated_disks(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "other.raw"
            with disk.open("xb") as stream:
                stream.truncate(book_image.SECTOR * book_image.SECTORS)
            with self.assertRaisesRegex(ValueError, "marker"):
                book_image.drive(disk)
            link = Path(tmp) / "link.raw"
            link.symlink_to(disk)
            for path in (link, Path(tmp)):
                with self.assertRaisesRegex(ValueError, "regular"):
                    book_image.drive(path)

    def test_missing_media(self):
        self.boot_error(b"card")
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "empty.raw"
            book_image.create(card)
            self.boot_error(b"partition", card)

    def test_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "broken.raw"
            book_image.create(card, fit=self.fit)
            base = book_image.BOOT * 512
            kernel = boot_fit.flatten(self.kernel.read_bytes())
            for at, data, reason in [
                (470, struct.pack("<I", book_image.START), b"partition"),
                (474, struct.pack("<I", 0xffffffff), b"partition"),
                (base, b"BAD!", b"header"),
                (base + 4, struct.pack(">I", boot_fit.MAX_FIT + 1), b"header"),
                (base + self.fit.index(b"inklab-qemu"), b"X", b"FIT"),
                (base + self.fit.index(kernel), bytes([kernel[0] ^ 1]), b"kernel CRC"),
                (base + self.fit.index(self.tree), b"X", b"DTB CRC"),
            ]:
                with self.subTest(offset=at):
                    with card.open("r+b") as f:
                        f.seek(at)
                        old = f.read(len(data))
                        f.seek(at)
                        f.write(data)
                    try:
                        self.boot_error(reason, card)
                    finally:
                        with card.open("r+b") as f:
                            f.seek(at)
                            f.write(old)

    def test_wrong_board_with_valid_crc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "wrong.dtb"
            tree.write_bytes(self.tree)
            subprocess.run(["fdtput", "-t", "u", tree, "/timer", "clock-frequency", "12000000"],
                           check=True)
            card = Path(tmp) / "wrong.raw"
            book_image.create(card, fit=boot_fit.pack(self.kernel, tree))
            self.boot_error(b"AO5 resources", card)

    def test_changed_route_with_valid_crc(self):
        # Independently exercise the ROM's copy of the DTB validator. The
        # virtual card and its generated FIT are intact for every case.
        for name, _, altered in irq_trial.cases(self.tree):
            with self.subTest(route=name), tempfile.TemporaryDirectory() as tmp:
                tree = Path(tmp) / "changed.dtb"
                tree.write_bytes(altered)
                card = Path(tmp) / "fixture.raw"
                book_image.create(card, fit=boot_fit.pack(self.kernel, tree))
                self.boot_error(b"AO5 resources", card)

    def test_header_reservations(self):
        self.assertEqual(list(reservations(self.tree)),
                         [(0x44000000, 0x15000), (0x44080000, 0x2a6600)])
        where, = struct.unpack_from(">I", self.tree, 16)
        with tempfile.TemporaryDirectory() as tmp:
            for name, offset, addr, length in [
                ("frame", 0, 0x40800000, 4096),
                ("staging", 0, 0x41000000, 4096),
                ("dtb-tail", 16, 0x44015000, 128),
                ("missing-terminator", 32, 0x50000000, 4096),
                ("overflow", 0, 0xfffffffffffffff0, 4096),
            ]:
                with self.subTest(name=name):
                    raw = bytearray(self.tree)
                    struct.pack_into(">QQ", raw, where + offset, addr, length)
                    if name in ("missing-terminator", "overflow"):
                        with self.assertRaises(ValueError):
                            list(reservations(raw))
                    tree = Path(tmp) / "test.dtb"
                    tree.write_bytes(raw)
                    card = Path(tmp) / f"{name}.raw"
                    book_image.create(card, fit=boot_fit.pack(self.kernel, tree))
                    self.boot_error(b"AO5 resources", card)

    def test_invalid_elf_layout(self):
        elf = self.kernel.read_bytes()
        phoff, = struct.unpack_from("<I", elf, 28)
        for offset, value in [(24, 0x40008004), (phoff+24, 7), (phoff+16, 0xffffffff)]:
            with self.subTest(offset=offset):
                bad = bytearray(elf)
                struct.pack_into("<I", bad, offset, value)
                with self.assertRaises(ValueError):
                    boot_fit.flatten(bad)


if __name__ == "__main__":
    unittest.main()
