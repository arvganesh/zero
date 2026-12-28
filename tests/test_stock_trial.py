"""Test the stock reader HTTP allowlist in memory, without opening a socket."""
from io import BytesIO
from types import SimpleNamespace
import unittest

from stock_trial import TrialHandler, address


class StockTrial(unittest.TestCase):
    def request(self, method="GET", path="/example", host="192.168.1.12:8787", identify=None):
        test = f"{method} {path} HTTP/1.0\r\nHost: {host}\r\n\r\n"
        request = SimpleNamespace(settimeout=lambda *_: None)
        request.response = BytesIO()
        request.makefile = lambda *_: BytesIO(test.encode("ascii"))
        request.sendall = request.response.write
        state = SimpleNamespace(page=b"only the reader", path="/example", host="192.168.1.12:8787", identify=identify)
        TrialHandler(request, ("127.0.0.1", 0), state)
        return request.response.getvalue().split(b"\r\n\r\n", 1)

    def test_single_document(self):
        headers, body = self.request()
        self.assertIn(b"200 OK", headers)
        self.assertIn(b"Cache-Control: no-store", headers)
        self.assertEqual(body, b"only the reader")
        self.assertEqual(self.request("HEAD")[1], b"")

    def test_reject_other_paths_and_hosts(self):
        for path in ("/", "/example/", "/example?extra", "/../README.md",
                     "/favicon.ico", "/Zero-source.zip", "/%2e%2e/README.md"):
            self.assertIn(b"404", self.request(path=path)[0])
        self.assertIn(b"404", self.request(host="another.host")[0])
        self.assertIn(b"501", self.request("POST")[0])

    def test_measurements_are_opt_in(self):
        self.assertIn(b"404", self.request(path="/example/id")[0])
        def measure(path="/example/id", **kwargs):
            return self.request(path=path, identify=b"measure", **kwargs)
        self.assertEqual(measure()[1], b"measure")
        self.assertEqual(measure(method="HEAD")[1], b"")
        self.assertIn(b"404", measure(host="elsewhere")[0])
        self.assertIn(b"404", measure("/example/id/extra")[0])
        self.assertEqual(measure("/example")[1], b"only the reader")

    def test_restricted_binding(self):
        for invalid in ("0.0.0.0", "::", "9.9.9.9", "localhost", "169.254.1.1"):
            with self.assertRaises(ValueError):
                address(invalid)
        for allowed in ("127.0.0.1", "10.0.0.2", "192.168.1.12", "172.16.0.7"):
            self.assertEqual(address(allowed), allowed)
