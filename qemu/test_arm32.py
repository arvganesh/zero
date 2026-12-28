"""Boot the private AO5 capture locally. Run from the project root."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import book_image, handoff_trial
from qemu.inspect_ao5 import inspect_elf


class Arm32Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        cls.command = amaro.build(True)
        cls.elf = (amaro.OUT / "demo-arm32.elf").read_bytes()

    def test_entry_and_segments(self):
        self.assertEqual(inspect_elf(self.elf), ("arm", 0x40008000))
        with self.assertRaises(ValueError):
            inspect_elf(self.elf[:256])
        bad = bytearray(self.elf)
        bad[24:28] = (0x40200000).to_bytes(4, "little")
        with self.assertRaises(ValueError):
            inspect_elf(bad)

    def test_reject_mismatched_tree(self):
        # Use only private temporary copies. The original capture stays intact.
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "test.dtb"
            for node, prop, cells in [
                ("/reserved-memory/pipeline_region", "reg", [0, 0x44600000, 0, 0x1200000]),
                ("/hwtcon_v2@14000000/epd", "dual_mode", [0]),
                ("/hwtcon_v2@14000000", "interrupts", [0, 172, 8]),
                ("/reserved-memory/consys-reserve-memory", "reg", [0, 0x41000000, 0, 0x1000]),
                ("/reserved-memory/consys-reserve-memory", "reg", [0, 0x41dff000, 0, 0x1000]),
                ("/serial@11002000", "interrupts", [0, 25, 8]),
                ("/i2c@1001e000", "interrupts", [0, 118, 8]),
                ("/i2c@1001e000/focaltech@38", "interrupts", [14, 2]),
                ("/i2c@1001e000/focaltech@38", "focaltech,display-coords", [0, 0, 1264, 1680]),
                ("/mmc@11230000", "interrupts", [0, 21, 8]),
                ("/mmc@11230000", "bus-width", [4]),
                ("/falcon", "max_blk_size", [1024]),
                ("/timer", "clock-frequency", [12000000]),
                ("/hwtcon_v2@14000000/epd", "panel_width", [1264]),
            ]:
                with self.subTest(node=node):
                    tree.write_bytes(amaro.LIVE_DTB.read_bytes())
                    subprocess.run(["fdtput", "-t", "u", tree, node, prop, *map(str, cells)], check=True)
                    cmd = self.command[:-1] + [f"loader,file={tree},addr=0x44000000,force-raw=on"]
                    handoff_trial.observe(cmd, 7)

    def test_reader(self):
        amaro.smoke(self.command)


class EmmcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        amaro.OUT.mkdir(parents=True, exist_ok=True)
        cls.command = amaro.build(True, book=True)

    def run_card(self, disk=None):
        args = self.command + (book_image.drive(disk) if disk else [])
        return subprocess.run(args + ["-display", "none", "-serial", "stdio"],
                              input=b"q", capture_output=True, timeout=10, check=True).stdout

    def test_missing_card(self):
        log = self.run_card()
        self.assertIn(b"MSDC sectors=0", log)
        self.assertIn(b"ERROR eMMC volume", log)
        self.assertNotIn(b"PAGE ", log)

    def test_bad_volume_and_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "test.raw"
            hashes = book_image.create(card)
            self.assertEqual(len(hashes), 8)
            self.assertEqual(card.stat().st_size, book_image.SECTOR * book_image.SECTORS)
            with self.assertRaises(FileExistsError):
                book_image.create(card)
            for offset, bad, error in [
                (510, b"xx", b"volume"),
                (458, bytes.fromhex("ffffffff"), b"volume"),
                (book_image.START * 512 + 36, bytes.fromhex("ffffffff"), b"volume"),
                ((book_image.START + book_image.RESERVED) * 512 + 12, b"\x03", b"volume"),
                ((book_image.DATA + book_image.CLUSTER) * 512, b"\xff", b"page 1"),
            ]:
                with self.subTest(offset=offset):
                    with card.open("r+b") as stream:
                        stream.seek(offset)
                        original = stream.read(len(bad))
                        stream.seek(offset)
                        stream.write(bad)
                    log = self.run_card(card)
                    self.assertIn(b"ERROR eMMC " + error, log)
                    self.assertNotIn(b"PAGE ", log)
                    with card.open("r+b") as stream:
                        stream.seek(offset)
                        stream.write(original)
            self.assertIn(b"PAGE 1 bpp=8", self.run_card(card))

    def test_single_page_import(self):
        # Use a different first page and confirm navigation clamps on both ends.
        with tempfile.TemporaryDirectory() as tmp:
            epub = Path(tmp) / "single page.epub"
            with ZipFile(book_image.SAMPLE) as src, ZipFile(epub, "x") as dst:
                for item in src.infolist():
                    data = src.read(item)
                    if item.filename == "book.opf":
                        start = data.index(b"<spine>") + len(b"<spine>")
                        end = data.index(b"</spine>")
                        data = data[:start] + b'<itemref idref="c3"/>' + data[end:]
                    dst.writestr(item, data)
            card = Path(tmp) / "test.raw"
            hashes = book_image.create(card, epub)
            self.assertEqual(hashes, [book_image.pages(book_image.SAMPLE)[2][0]])
            amaro.smoke(self.command + book_image.drive(card), hashes=hashes, folder=Path(tmp))

    def test_real_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            card = Path(tmp) / "test.raw"
            hashes = book_image.create(card)
            before = card.stat().st_mtime_ns
            amaro.smoke(self.command + book_image.drive(card), hashes=hashes, folder=Path(tmp))
            self.assertEqual(card.stat().st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()
