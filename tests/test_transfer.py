"""Loopback-only transfer tests. All uploads land in per-test temporary folders."""
import argparse
import base64
import hashlib
import concurrent.futures
import contextlib
import http.client
import io
import os
from pathlib import Path
import re
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile

import transfer


def make_epub():
    # A minimal OCF container for transport checks, without a book spine.
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", "<container/>")
    return data.getvalue()


class ValidationTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("INKLAB_TRANSFER_QR") == "1",
                         "Set INKLAB_TRANSFER_QR=1 with the macOS Swift toolchain installed")
    def test_qr_round_trip(self):
        # Encode a fixed fixture and reconstruct it from the terminal half blocks.
        link = "https://192.168.0.10:40400/#" + "a"*43 + "." + "f"*64
        qr = transfer.pairing_qr(link)
        lines = re.sub(r"\x1b\[[0-9;]+m", "", qr).splitlines()
        pixels = bytearray()
        for line in lines:
            for mask in (1, 2):
                row = bytearray()
                for c in line:
                    value = 0 if " ▀▄█".index(c) & mask else 255
                    row += bytes((value, value, value, 255))*8
                pixels += row*8
        swift = f"""
        import Foundation
        import CoreImage
        import Vision
        let data = FileHandle.standardInput.readDataToEndOfFile()
        let img = CIImage(bitmapData: data, bytesPerRow: {len(lines[0])*8*4},
            size: CGSize(width: {len(lines[0])*8}, height: {len(lines)*16}),
            format: .RGBA8, colorSpace: CGColorSpaceCreateDeviceRGB())
        let request = VNDetectBarcodesRequest()
        request.symbologies = [.qr]
        let handler = VNImageRequestHandler(ciImage: img)
        do {{
            try handler.perform([request])
            for x in request.results ?? [] {{print(x.payloadStringValue ?? "")}}
        }} catch {{print(error)}}
        """
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["/usr/bin/swift", "-module-cache-path", tmp, "-e", swift],
                                    input=bytes(pixels), capture_output=True, timeout=30, check=True)
            self.assertEqual(result.stdout.decode().strip(), link)

    def test_addresses(self):
        for bad in ["0.0.0.0", "127.0.0.1", "localhost", "::", "8.8.8.8", "224.1.1.1", "172.32.1.1"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                transfer.lan_address(bad)
        for valid in ["10.0.0.10", "192.168.1.5", "172.16.9.2"]:
            self.assertEqual(transfer.lan_address(valid), valid)

    def test_format_gates(self):
        self.assertTrue(transfer.validate(make_epub(), "epub"))
        for bad in [b"PK\x03\x04", b"", b"\x00", b"\xff", b"   "]:
            self.assertFalse(transfer.validate(bad, "epub"))
        for bad in [b"", b"\x00", b"\xff", b"   ", b"x" * (transfer.LIMIT + 1)]:
            self.assertFalse(transfer.validate(bad, "txt"))
        self.assertTrue(transfer.validate("Hello, Dünya!".encode(), "txt"))

    def test_no_symlinks_or_permissive_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "books"
            folder.mkdir()
            folder.chmod(0o755)
            with self.assertRaises(PermissionError):
                transfer.open_inbox(folder)
            folder.chmod(0o700)
            link = Path(temp) / "link"
            link.symlink_to(folder)
            with self.assertRaises(OSError):
                transfer.open_inbox(link)


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="inklab-tests-")
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "books"
        self.server = transfer.Inbox("127.0.0.1", self.dest)
        self.addCleanup(self.server.server_close)
        self.t = threading.Thread(target=self.server.receive, daemon=True)
        self.t.start()
        self.addCleanup(self.t.join, 2)
        self.addCleanup(self.server.done.set)
        self.pem = ssl.get_server_certificate(self.server.server_address, timeout=3)
        self.assertEqual(transfer.fingerprint(self.pem), self.server.pin)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.load_verify_locations(cadata=self.pem)

    def request(self, method="POST", path="/upload", body=b"Text", **overwrite):
        headers = {
            "Origin": self.server.origin,
            "Authorization": "Bearer " + self.server.token,
            "X-InkLab-Format": "txt",
            "Content-Type": "application/octet-stream",
        } if method == "POST" else {}
        headers.update(overwrite)
        conn = http.client.HTTPSConnection(*self.server.server_address, context=self.context, timeout=4)
        with contextlib.closing(conn):
            conn.request(method, path, body if method == "POST" else None, headers)
            response = conn.getresponse()
            return response.status, response.read(), response.headers

    def test_mobile_page_never_embeds_secret_or_books(self):
        (self.dest / "test.txt").write_text("Never serve this")
        code, page, headers = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertNotIn(self.server.token.encode(), page)
        self.assertIn(b"replaceState", page)
        self.assertNotIn(b"@NONCE@", page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        for url in ["/test.txt", "/../test.txt", "/upload", "/?token=hidden"]:
            self.assertEqual(self.request("GET", url)[0], 404)

    def test_validation_before_storage(self):
        cases = [
            (403, {"Authorization": "Bearer incorrect"}),
            (403, {"Origin": "null"}),
            (403, {"Host": "wrong.invalid"}),
            (413, {"Content-Length": str(transfer.LIMIT+1)}),
            (411, {"Content-Length": "-1"}),
            (415, {"X-InkLab-Format": "../surprise"}),
            (415, {"Content-Type": "text/html"}),
            (415, {"Content-Encoding": "gzip"}),
            (415, {"Transfer-Encoding": "chunked"}),
            (422, {"X-InkLab-Format": "epub"}),
            (422, {"body": b"\x00\xff"}),
        ]
        for expected, fields in cases:
            with self.subTest(fields=fields):
                self.assertEqual(self.request(**fields)[0], expected)
                self.assertEqual(list(self.dest.iterdir()), [])

    def test_pinned_sender_and_automatic_stop(self):
        source = self.dest.parent / "input.epub"
        original = make_epub()  # ZIP headers include the creation time.
        source.write_bytes(original)
        forged = self.server.link.split(".")  # token and address are private test values
        forged[-1] = "0"*64
        with self.assertRaisesRegex(ValueError, "certificate"):
            transfer.send_book(source, ".".join(forged))
        self.assertEqual(list(self.dest.iterdir()), [])
        transfer.send_book(source, self.server.link)
        self.t.join(2)
        self.assertFalse(self.t.is_alive())
        self.assertTrue(self.server.done.is_set())
        received, = self.dest.iterdir()
        self.assertEqual(received.suffix, ".epub")
        self.assertEqual(received.read_bytes(), original)
        self.assertEqual(received.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)

    def test_exactly_one_successful_upload(self):
        # A second simultaneous client can lose the race before it finishes
        # its handshake, or get a busy/expired reply. It must never save twice.
        barrier = threading.Barrier(2)
        def upload(n):
            barrier.wait(timeout=4)
            try:
                return self.request(body=bytes([n])*16384)[0]
            except (OSError, http.client.HTTPException):
                return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(upload, [65,66]))
        self.assertEqual(codes.count(201), 1)
        received, = self.dest.iterdir()
        self.assertIn(received.read_bytes(), (b"A"*16384, b"B"*16384))

    @unittest.skipUnless(os.environ.get("INKLAB_TRANSFER_BROWSER") == "1",
                         "Set INKLAB_TRANSFER_BROWSER=1 with Node, Playwright and Chrome installed")
    def test_phone_flow(self):
        # Trust only this test's temporary certificate key in an isolated headless profile.
        key = subprocess.check_output(["openssl", "x509", "-pubkey", "-noout"],
                                      input=self.pem.encode("ascii"))
        spki = subprocess.check_output(["openssl", "pkey", "-pubin", "-outform", "DER"], input=key)
        pin = base64.b64encode(hashlib.sha256(spki).digest()).decode("ascii")
        js = """
        import {chromium} from 'playwright';
        import assert from 'node:assert/strict';
        import {readFileSync} from 'node:fs';
        const [url, pin] = readFileSync(0, 'utf8').split(' ');
        const browser = await chromium.launch({channel:'chrome', headless:true,
            args:['--ignore-certificate-errors-spki-list='+pin]});
        try {
          const page = await browser.newPage({viewport:{width:360,height:780}, isMobile:true});
          page.setDefaultTimeout(4000);
          const errors=[];
          page.on('pageerror', e=>errors.push(e.message));
          await page.goto(url);
          assert.ok(!page.url().includes('#'));
          assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
          const button = page.getByRole('button', {name:'Send to Mac'});
          assert.ok(await button.isDisabled());
          await page.setInputFiles('input[type=file]', {name:'ok.txt',mimeType:'text/plain',
              buffer:Buffer.from('Wireless reader test')});
          await button.click();
          await page.getByRole('heading',{name:'Book received'}).waitFor();
          assert.equal(errors.length,0);
        } finally {await browser.close();}
        """
        result = subprocess.run(["node", "--input-type=module", "-e", js],
                                input=f"{self.server.link} {pin}", text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.replace(self.server.token, "[private]"))
        received, = self.dest.iterdir()
        self.assertEqual(received.read_bytes(), b"Wireless reader test")

    def test_expiration(self):
        self.server.expires = time.monotonic() - 1
        self.t.join(2)
        self.assertFalse(self.t.is_alive())
        self.assertTrue(self.server.expired())
        self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
