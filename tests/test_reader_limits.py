"""Real reader-binary EPUB fixtures for InkLab USB/reader contract checks.

Exercises `reader/src/main.rs` import limits and the unbounded chapter count
against a compiled reader binary (no source-only claims).
"""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "target/debug/reader"


def make_epub(chapters=1, extra_entries=(), big_entry=False, filler=False):
    data = BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OPS/package.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        manifest = []
        spine = []
        for i in range(chapters):
            manifest.append(
                f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>'
            )
            spine.append(f'<itemref idref="c{i}"/>')
            z.writestr(
                f"OPS/c{i}.xhtml",
                f'<html xmlns="http://www.w3.org/1999/xhtml"><body><p>chapter {i} text</p></body></html>',
            )
        z.writestr(
            "OPS/package.opf",
            '<package xmlns="http://www.idpf.org/2007/opf"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title>'
            '<dc:creator>A</dc:creator></metadata><manifest>'
            + "".join(manifest)
            + "</manifest><spine>"
            + "".join(spine)
            + "</spine></package>",
        )
        for name in extra_entries:
            z.writestr(name, b"", compress_type=ZIP_STORED)
        if big_entry:
            z.writestr("OPS/big.bin", b"a" * (13 * 1024 * 1024), compress_type=ZIP_DEFLATED)
        if filler:
            z.writestr("OPS/filler.bin", b"b" * (12 * 1024 * 1024 + 4096), compress_type=ZIP_STORED)
    return data.getvalue()


def parse_fields(raw):
    out = []
    pos = 0
    while pos + 4 <= len(raw):
        (n,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        out.append(raw[pos:pos + n])
        pos += n
    return out


class ReaderLimitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not READER.exists():
            res = subprocess.run(
                ["cargo", "build", "-p", "reader", "--quiet"], cwd=ROOT,
                text=True, capture_output=True,
            )
            if res.returncode or not READER.exists():
                raise unittest.SkipTest(f"reader not built: {res.stderr[-300:]}")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_reader(self, data, name):
        path = self.dir / name
        path.write_bytes(data)
        res = subprocess.run(
            [str(READER), str(path), "--room-text"],
            text=True, capture_output=True,
        )
        return res

    def test_normal_epub_imports(self):
        res = self.run_reader(make_epub(chapters=2), "ok.epub")
        self.assertEqual(res.returncode, 0, res.stderr)
        fields = parse_fields(res.stdout.encode("latin1"))
        self.assertEqual(fields[:2], [b"T", b"A"])
        self.assertEqual(len(fields), 4)

    def test_file_over_12_mib_rejected(self):
        res = self.run_reader(make_epub(filler=True), "bigfile.epub")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("EPUB exceeds 12 MiB", res.stderr)

    def test_more_than_4096_zip_entries_rejected(self):
        res = self.run_reader(make_epub(extra_entries=[f"x/{i}" for i in range(4100)]),
                              "entries.epub")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Archive exceeds import limits", res.stderr)

    def test_entry_over_12_mib_rejected(self):
        res = self.run_reader(make_epub(big_entry=True), "entry.epub")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Encrypted or oversized ZIP entry", res.stderr)

    def test_no_chapter_count_limit(self):
        n = 700
        res = self.run_reader(make_epub(chapters=n), "many.epub")
        self.assertEqual(res.returncode, 0, res.stderr)
        fields = parse_fields(res.stdout.encode("latin1"))
        self.assertEqual(fields[:2], [b"T", b"A"])
        self.assertEqual(len(fields) - 2, n)  # 700 chapters accepted, no cap


if __name__ == "__main__":
    unittest.main()
