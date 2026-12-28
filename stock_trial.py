"""Build the stock-browser demo offline, or temporarily serve the demo and optional browser measurements."""
import argparse
from base64 import b64encode
import hashlib
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import secrets
import subprocess
import time

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "Zero-Paperwhite.html"
LAN = [ipaddress.ip_network(cidr) for cidr in
       ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def encode(data):
    return b64encode(data).decode("ascii")


def build():
    subprocess.run(["node", "stock/render.cjs"], cwd=ROOT, check=True)
    root = ROOT / "target" / "stock"
    books = json.loads((root / "pages.json").read_text(encoding="utf-8"))
    for kind in ("story", "plate", "bitmap", "mono"):
        for number, item in enumerate(books[kind], 1):
            image = (root / f"{kind}-{number}.png").read_bytes()
            item["src"] = "data:image/png;base64," + encode(image)
    # Plain HTML is still useful if scripting or images have been disabled.
    text = (ROOT / "samples" / "The-Crossing.txt").read_text(encoding="utf-8")
    chapters = text.strip().split("\n\n\n")
    links, sections = [], []
    for number, chapter in enumerate(chapters, 1):
        title, *parts = escape(chapter).split("\n\n")
        links.append(f'<p><a href="#c{number}">{title}</a></p>')
        body = "".join(f"<p>{p}</p>" for p in parts)
        sections.append(f'<h2 id="c{number}">{title}</h2>{body}<a href="#text">Contents</a>')
    fallback = "<h1>Zero · The Crossing</h1>" + "".join(links + sections)
    source = (ROOT / "stock" / "reader.html").read_text(encoding="utf-8")
    data = json.dumps(books, separators=(",", ":")).replace("<", "\\u003c")
    source = source.replace("__PLAIN_TEXT__", fallback).replace("__PAGES__", data)
    script = source.split("<script>", 1)[1].split("</script>", 1)[0]
    html = source.replace("__SCRIPT_HASH__", encode(hashlib.sha256(script.encode()).digest()))
    OUT.write_bytes(html.encode("utf-8"))
    print(f"Built {OUT.name} ({OUT.stat().st_size:,} bytes)")


def address(value):
    if value == "auto":
        for name in ("en0", "en1"):
            result = subprocess.run(["/usr/sbin/ipconfig", "getifaddr", name],
                                    capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                candidate = result.stdout.strip()
                if any(ipaddress.ip_address(candidate) in net for net in LAN):
                    return candidate
        raise ValueError("No private address on en0/en1. Pass the Mac's Wi-Fi IPv4 address.")
    ip = ipaddress.IPv4Address(value)
    if str(ip) == "127.0.0.1" or any(ip in net for net in LAN):
        return str(ip)
    raise ValueError("Use 127.0.0.1 or a private LAN IPv4 address.")


class TrialHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        pass  # No IP address, device identifiers or URL in access logs.

    def do_GET(self):
        self.reply(True)

    def do_HEAD(self):
        self.reply(False)

    def reply(self, body):
        page = self.server.page if self.path == self.server.path else None
        if self.path == self.server.path + "/id":
            page = getattr(self.server, "identify", None)
        if page is None or self.headers.get("Host") != self.server.host:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            try:
                self.wfile.write(page)
            except (OSError, TimeoutError):
                return
            print("Sent HTML. Check the screen to confirm rendering.", flush=True)


def server(ip, port, page):
    httpd = ThreadingHTTPServer((address(ip), port), TrialHandler)
    httpd.host = "%s:%d" % httpd.server_address
    httpd.page = page
    httpd.path = "/" + secrets.token_hex(4)
    return httpd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="Rebuild from built-in assets")
    parser.add_argument("--listen", metavar="IP", help="Private Wi-Fi IPv4 or auto on macOS")
    parser.add_argument("--identify", action="store_true", help="Also serve the browser measurement page")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--minutes", type=int, default=20, choices=range(1, 61), metavar="N")
    args = parser.parse_args()
    if args.build or not args.listen:
        build()
    if not args.listen:
        return
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port from 1024 to 65535.")
    try:
        identify = (ROOT / "stock/identify.html").read_bytes() if args.identify else None
        httpd = server(args.listen, args.port, OUT.read_bytes())
        httpd.identify = identify
    except (OSError, ValueError) as err:
        parser.error(str(err))
    with httpd:
        print(f"Open http://{httpd.host}{httpd.path} on the Kindle.", flush=True)
        if args.identify:
            print(f"Browser measurements at http://{httpd.host}{httpd.path}/id", flush=True)
        print(f"Trial available for {args.minutes} minutes. Ctrl-C stops it.",
              flush=True)
        deadline = time.monotonic() + args.minutes * 60
        httpd.timeout = 0.5
        try:
            while time.monotonic() < deadline:
                httpd.handle_request()
        except KeyboardInterrupt:
            pass
        print("Sample server stopped.")


if __name__ == "__main__":
    main()
