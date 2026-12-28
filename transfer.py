#!/usr/bin/env python3
"""Zero single-file inbox for personal, trusted networks. See docs/transfer.md."""
from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import http.client
import http.server
import ipaddress
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

LIMIT = 12 * 1024 * 1024
LIFETIME = 300
INBOX = Path.home() / "Downloads" / "Zero Inbox"
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
TYPES = ("txt", "epub")


def lan_address(value: str) -> str:
    try:
        ip = ipaddress.IPv4Address(value)
        if any(ip in network for network in PRIVATE):
            return str(ip)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use this computer’s private Wi-Fi IPv4 address")


def fingerprint(pem: str) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def new_identity(address: str) -> tuple[ssl.SSLContext, str]:
    """Generate an ephemeral server identity. No certificate is installed globally."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(prefix="inklab-") as tmp:
        cert = Path(tmp) / "cert.pem"
        key = Path(tmp) / "key.pem"
        # An explicit config works with OpenSSL and Apple's LibreSSL.
        config = Path(tmp) / "server.cnf"
        config.write_text(
            "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=server\n"
            "[dn]\nCN=Zero Inbox\n"
            "[server]\nbasicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
            f"subjectAltName=IP:{address}\n", encoding="ascii")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
             "-days", "1", "-config", str(config), "-keyout", str(key), "-out", str(cert)],
            capture_output=True, check=True, timeout=20)
        context.load_cert_chain(cert, key)
        pin = fingerprint(cert.read_text(encoding="ascii"))
    return context, pin


def open_inbox(folder: Path) -> int:
    """Keep a handle to this private directory. Never use a sender's filename."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise PermissionError(f"Choose an owner-only directory for {folder}")
    return fd


def validate(body: bytes, kind: str) -> bool:
    if not body or len(body) > LIMIT:
        return False
    if kind == "txt":
        try:
            return b"\x00" not in body and bool(body.decode("utf-8-sig").strip())
        except UnicodeError:
            return False
    if kind == "epub":
        # Inspect the OCF signature only. Never extract or render on the receiver.
        return (len(body) >= 80 and body.startswith(b"PK\x03\x04") and body[6] & 1 == 0
                and body[8:10] == b"\x00\x00"
                and body[26:30] == b"\x08\x00\x00\x00"
                and body[30:58] == b"mimetypeapplication/epub+zip"
                and b"PK\x05\x06" in body[-65557:])
    return False


def publish(directory: int, kind: str, body: bytes) -> str:
    """A partial upload stays hidden. A hard link publishes without overwriting."""
    if kind not in TYPES:
        raise ValueError("Unknown format")
    identity = secrets.token_hex(8)
    tmp = f".incoming-{identity}"
    name = f"Book {time.strftime('%Y-%m-%d %H.%M.%S')} {identity[:6]}.{kind}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(body)
            file.flush()
            os.fsync(file.fileno())
        os.link(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        os.unlink(tmp, dir_fd=directory)
    return name


class Inbox(http.server.ThreadingHTTPServer):
    """Bound requests and terminate after one successful upload or timeout."""
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 6
    timeout = 0.2

    def __init__(self, address: str, folder: Path = INBOX, *, lifetime: int = LIFETIME):
        if address != "127.0.0.1":
            address = lan_address(address)
        self.context, self.pin = new_identity(address)
        self.token = secrets.token_urlsafe(32)
        self.busy = threading.Lock()
        self.slots = threading.BoundedSemaphore(6)
        self.done = threading.Event()
        self.saved = None
        self.directory = open_inbox(folder)
        try:
            super().__init__((address, 0), Handler)
        except Exception:
            self.close_inbox()
            raise
        self.host = f"{address}:{self.server_port}"
        self.origin = "https://" + self.host
        self.link = f"{self.origin}/#{self.token}.{self.pin}"
        self.expires = time.monotonic() + lifetime

    def server_bind(self):
        # HTTPServer normally performs a reverse DNS lookup. The local numeric
        # address is all we need for an exact Origin and Host check.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def expired(self):
        return self.done.is_set() or time.monotonic() >= self.expires

    def receive(self):
        while not self.expired():
            self.handle_request()

    def close_inbox(self):
        if self.directory is not None:
            os.close(self.directory)
            self.directory = None

    def server_close(self):
        self.done.set()
        super().server_close()
        self.close_inbox()

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except Exception:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        # Handshake in the worker so a stalled client cannot hold up the listener.
        try:
            request.settimeout(8)
            with self.context.wrap_socket(request, server_side=True) as channel:
                self.finish_request(channel, client_address)
                # Give rejected POSTs a brief chance to receive the response.
                # Closing immediately with unread request data can reset TCP.
                channel.settimeout(0.12)
                for _ in range(8):
                    if not channel.recv(16384):
                        break
        except OSError:
            pass  # Handshake failure or disconnect. No logging of HTTP data.
        finally:
            request.close()
            self.slots.release()


class Handler(http.server.BaseHTTPRequestHandler):
    server: Inbox
    server_version = "Zero"
    sys_version = ""

    def log_message(self, *_args):
        pass

    def send_error(self, code, *_args, **_kwargs):
        self.reply(code, "Unsupported request.")

    def reply(self, code: int, text: str, nonce: str = ""):
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if nonce else "text/plain") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        policy = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if nonce:
            policy += f"; connect-src 'self'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        if getattr(self, "command", "") != "HEAD":
            self.wfile.write(data)

    def allowed(self, path: str) -> bool:
        if self.server.expired():
            self.reply(410, "This pairing has expired.")
        elif self.headers.get_all("Host") != [self.server.host]:
            self.reply(403, "Invalid host.")
        elif self.path != path:
            self.reply(404, "No such resource.")
        else:
            return True
        return False

    def do_GET(self):
        if self.allowed("/"):
            nonce = secrets.token_urlsafe(18)
            self.reply(200, PAGE.replace("@NONCE@", nonce), nonce)

    def do_POST(self):
        if not self.allowed("/upload"):
            return
        server = self.server
        auth = self.headers.get_all("Authorization", [])
        if (self.headers.get_all("Origin") != [server.origin]
                or len(auth) != 1 or not auth[0].isascii()
                or not secrets.compare_digest(auth[0], "Bearer " + server.token)):
            return self.reply(403, "Use the complete link from the receiving Mac.")
        kinds = self.headers.get_all("X-InkLab-Format", [])
        if (len(kinds) != 1 or kinds[0] not in TYPES
                or self.headers.get_all("Content-Type") != ["application/octet-stream"]
                or "Content-Encoding" in self.headers or "Transfer-Encoding" in self.headers):
            return self.reply(415, "Choose an EPUB or UTF-8 text file.")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
            return self.reply(411, "Supply exactly one file size.")
        size = int(lengths[0])
        if not 0 < size <= LIMIT:
            return self.reply(413, "Choose a nonempty file of at most 12 MiB.")
        if not server.busy.acquire(blocking=False):
            return self.reply(409, "Another transfer is in progress.")
        try:
            if server.expired() or server.saved:
                return self.reply(410, "This pairing has expired.")
            body = self.rfile.read(size)
            if len(body) != size or not validate(body, kinds[0]):
                return self.reply(422, "Check the file format. Use UTF-8 text or a standard EPUB.")
            if server.expired():
                return self.reply(410, "This pairing has expired.")
            try:
                server.saved = publish(server.directory, kinds[0], body)
            except OSError:
                return self.reply(500, "The receiver could not save the file.")
            try:
                self.reply(201, "Saved in Zero Inbox.")
            finally:
                server.done.set()
        finally:
            server.busy.release()


def send_book(book: Path, link: str):
    """Trust only the certificate paired through the private link."""
    kind = book.suffix.lower()[1:]
    if kind not in TYPES or not book.is_file() or not 0 < book.stat().st_size <= LIMIT:
        raise ValueError("Choose a .txt or .epub file up to 12 MiB")
    url = urlsplit(link)
    match = re.fullmatch(r"([A-Za-z0-9_-]{43})\.([0-9a-f]{64})", url.fragment)
    if (not match or url.scheme != "https" or url.path != "/" or url.query
            or not url.hostname or not url.port or url.netloc != f"{url.hostname}:{url.port}"):
        raise ValueError("Invalid pairing link")
    if url.hostname != "127.0.0.1":
        lan_address(url.hostname)
    token, pin = match.groups()
    # No credentials are sent while obtaining the certificate.
    pem = ssl.get_server_certificate((url.hostname, url.port), timeout=5)
    if not secrets.compare_digest(fingerprint(pem), pin):
        raise ValueError("Receiver certificate does not match. Start a new pairing.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=pem)
    conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=12, context=context)
    with contextlib.closing(conn), book.open("rb") as file:
        body = file.read(LIMIT + 1)
        if not validate(body, kind):
            raise ValueError("Check the file format. Use UTF-8 text or a standard EPUB.")
        conn.connect()
        if not secrets.compare_digest(hashlib.sha256(conn.sock.getpeercert(True)).hexdigest(), pin):
            raise ValueError("Receiver certificate changed")
        conn.request("POST", "/upload", body, {
            "Origin": "https://" + url.netloc, "Content-Type": "application/octet-stream",
            "Authorization": "Bearer " + token, "X-InkLab-Format": kind})
        response = conn.getresponse()
        if response.status != 201:
            raise ValueError(f"Receiver declined the transfer (HTTP {response.status})")

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#f6f5ef">
<title>Send a book · Zero</title>
<style nonce="@NONCE@">
*{box-sizing:border-box}
body{margin:0;background:#f6f5ef;color:#182b27;font:16px/1.5 system-ui,sans-serif}
main{max-width:500px;margin:auto;padding:clamp(22px,6vw,38px)}
header,footer,.brand,label{display:flex;align-items:center;gap:10px}
header{justify-content:space-between;padding-bottom:16px;border-bottom:1px solid #c0c9bf}
.brand{font:600 24px Georgia,serif;letter-spacing:-.05em}
small,footer{font:600 11px/1.4 system-ui;letter-spacing:.1em;text-transform:uppercase}
small{color:#146753}
h1{font:normal clamp(38px,10vw,52px)/1.12 Georgia,serif;letter-spacing:-.045em;margin:48px 0 14px}
p{color:#4a5c54;margin:0 0 25px}
label{background:#fffefa;padding:20px 16px;border:1px dashed #849990;border-radius:14px;cursor:pointer}
label svg{flex:none;color:#146753}
#chosen{flex:1;overflow-wrap:anywhere;font-weight:600}
input{position:absolute;opacity:0;width:1px;height:1px}
input:focus-visible+label,button:focus-visible{outline:3px solid #ce663a;outline-offset:4px}
button{border:0;width:100%;padding:16px;color:white;background:#146753;border-radius:12px;
 font:600 16px system-ui;cursor:pointer;margin:18px 0}
button:disabled{background:#ccd5cd;color:#4a5c54;cursor:default}
progress{width:100%;height:8px;accent-color:#146753}
#status{font-size:14px;min-height:2.9em}
footer{color:#50665c;border-top:1px solid #c0c9bf;padding-top:20px;margin-top:30px}
footer:before{content:"";width:8px;height:8px;border-radius:50%;background:#ce663a}
</style></head>
<body><main>
<header><div class="brand"><svg width="27" height="27" viewBox="0 0 28 28" fill="none"
 stroke="currentColor" stroke-width="1.8" aria-hidden="true">
 <path d="M2 5q6-1 12 3q6-4 12-3v17q-6-1-12 3q-6-4-12-3Z M14 8v17"/>
 <path stroke="#ce663a" d="M6 10l4 1m-4 4 4 1"/></svg>Zero</div><small>Local transfer</small></header>
<h1>Send a book</h1>
<p id="hint">Choose a text file or an EPUB up to 12 MiB. It will go straight to the inbox on your Mac.</p>
<input id="file" type="file" accept=".txt,.epub" aria-describedby="hint">
<label for="file">
<svg width="26" height="30" viewBox="0 0 26 30" fill="none" stroke="currentColor" stroke-width="1.6"
 aria-hidden="true"><path d="M4 2h12l6 6v20H4ZM16 2v7h6M13 12v10m-5-5h10"/></svg>
<span id="chosen">Choose a file</span>
<svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.6"
 aria-hidden="true"><path d="m6 3 6 6-6 6"/></svg></label>
<button id="send" disabled>Send to Mac</button>
<progress id="progress" max="1" hidden aria-label="Transfer progress"></progress>
<p role="status" id="status">One file per link. Pairing lasts five minutes.</p>
<footer>Private inbox · No cloud storage</footer>
</main><script nonce="@NONCE@">
'use strict';
const $ = id => document.getElementById(id);
const file = $('file'), send = $('send'), progress = $('progress'), statusLine = $('status');
const fragment = location.hash.slice(1);
history.replaceState(null, '', '/');
const match = /^([A-Za-z0-9_-]{43})\.[a-f0-9]{64}$/.exec(fragment);
if (!match) {
  file.disabled = true;
  statusLine.textContent = 'Open the full pairing link from the receiving Mac.';
}
file.onchange = () => {
  const book = file.files[0];
  send.disabled = true;
  if (!book) return;
  $('chosen').textContent = book.name;
  if (!/\.(epub|txt)$/i.test(book.name) || book.size === 0 || book.size > 12*1024*1024) {
    statusLine.textContent = 'Select a nonempty .epub or .txt up to 12 MiB.';
    return;
  }
  send.disabled = !match;
  statusLine.textContent = (book.size/1024).toLocaleString(undefined, {maximumFractionDigits:1}) + ' KiB · Ready to send';
};
send.onclick = () => {
  const book = file.files[0];
  if (!book || !match || send.disabled) return;
  send.disabled = file.disabled = true;
  progress.hidden = false;
  progress.value = 0;
  send.textContent = 'Sending…';
  statusLine.textContent = 'Keep this page open.';
  const done = (message, ok=false) => {
    progress.hidden = true;
    statusLine.textContent = message;
    send.textContent = ok ? 'Sent' : 'Try again';
    send.disabled = file.disabled = ok;
    if (ok) {
      document.querySelector('h1').textContent = 'Book received';
      $('hint').textContent = 'On your Mac, open Zero and choose the book from Downloads → Zero Inbox.';
    }
  };
  const upload = new XMLHttpRequest();
  upload.open('POST', '/upload');
  upload.timeout = 45000;
  upload.setRequestHeader('Authorization', 'Bearer ' + match[1]);
  upload.setRequestHeader('Content-Type', 'application/octet-stream');
  upload.setRequestHeader('X-InkLab-Format', book.name.split('.').pop().toLowerCase());
  upload.upload.onprogress = e => { if (e.lengthComputable) progress.value = e.loaded / e.total; };
  upload.onload = () => {
    if (upload.status === 201) done('This link is now closed.', true);
    else done(upload.responseText || 'Check the file and the pairing link.');
  };
  upload.onerror = upload.ontimeout = () => done('Check the Mac inbox. If the book is missing, start a new pairing.');
  upload.send(book);
};
</script></body></html>"""


def pairing_qr(link: str) -> str:
    """Optional macOS Core Image QR. The pairing link is passed over stdin."""
    swift = """import CoreImage
import Foundation
let data = FileHandle.standardInput.readDataToEndOfFile()
guard let image = CIFilter(name: "CIQRCodeGenerator",
   parameters:["inputMessage":data,"inputCorrectionLevel":"M"])?.outputImage else {exit(1)}
let n = Int(image.extent.width)
var pixels = [UInt8](repeating: 0,count: n*n*4)
let ctx = CIContext(options:[.useSoftwareRenderer:true])
ctx.render(image, toBitmap: &pixels, rowBytes:n*4, bounds:image.extent, format:.RGBA8,
   colorSpace:CGColorSpaceCreateDeviceRGB())
for y in 0..<n {
 let txt = (0..<n).map { pixels[4*(y*n+$0)] < 128 ? "#" : " " }.joined()
 print(txt)
}
"""
    if sys.platform != "darwin":
        raise ValueError("The terminal QR option requires macOS")
    with tempfile.TemporaryDirectory(prefix="inklab-qr-") as cache:
        result = subprocess.run(["/usr/bin/swift", "-module-cache-path", cache, "-e", swift], input=link,
                                capture_output=True, text=True, timeout=25, check=True)
    raw = result.stdout.splitlines()
    if (not 23 <= len(raw) <= 180
            or any(len(row) != len(raw) or set(row)-{" ", "#"} for row in raw)
            or raw[1][1:8] != "#######"):
        raise ValueError("Invalid QR matrix")
    # Add a white quiet zone and pack two vertical cells into one terminal glyph.
    width = len(raw) + 8
    if shutil.get_terminal_size().columns <= width:
        raise ValueError("Widen your terminal to display the code")
    rows = [" " * width] * 4 + ["    " + r + "    " for r in raw] + [" " * width] * 5
    output = []
    for top, bottom in zip(rows[::2], rows[1::2]):
        line = "".join(" ▀▄█"[(a == "#") + 2 * (b == "#")] for a, b in zip(top, bottom))
        output.append("\033[38;2;0;0;0;48;2;255;255;255m" + line + "\033[0m")
    return "\n".join(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--lan", metavar="PRIVATE_IP", type=lan_address,
                       help="Bind only this private IPv4 address. Default is loopback.")
    group.add_argument("--send", type=Path, metavar="BOOK",
                       help="Send from a second computer. Paste the pairing link when prompted.")
    parser.add_argument("--qr", action="store_true",
                        help="Also display a terminal QR using macOS Swift and Core Image.")
    opts = parser.parse_args()
    if opts.qr and not opts.lan:
        parser.error("--qr requires --lan with a private IPv4 address")
    if opts.send:
        send_book(opts.send, getpass.getpass("Private pairing link (hidden) ").strip())
        print("Book received by the paired Mac.")
        return 0
    if not sys.stdout.isatty():
        parser.error("Use an interactive terminal so the pairing link stays out of redirected logs.")
    with Inbox(opts.lan or "127.0.0.1") as server:
        print("Zero Inbox  /  " + ("Local network" if opts.lan else "This Mac only"))
        print("One book · 12 MiB max · 5 minutes · Ctrl+C to cancel")
        print("Keep this one-use link private.")
        if opts.qr:
            try:
                print(pairing_qr(server.link))
            except (OSError, ValueError, subprocess.SubprocessError):
                print("QR unavailable. Use the link below.")
        print(server.link)
        print("Verify the receiver’s SHA-256 certificate fingerprint before using the browser.")
        print(":".join(re.findall("..", server.pin.upper())))
        print("On another computer you can also run python3 transfer.py --send BOOK")
        server.receive()
        if server.saved:
            print("Received", INBOX / server.saved)
            return 0
        print("Pairing expired.")
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nPairing stopped.")
        raise SystemExit(130)
    except (OSError, ValueError, subprocess.SubprocessError, argparse.ArgumentTypeError,
            http.client.HTTPException) as exc:
        print(f"Transfer failed — {exc}", file=sys.stderr)
        raise SystemExit(1)
