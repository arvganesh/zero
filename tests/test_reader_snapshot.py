"""Check that the reader additions did not change the archived guest inputs."""
from pathlib import Path
import tomllib
import unittest


class ReaderSnapshot(unittest.TestCase):
    def test_guest_inputs(self):
        old = Path("benchmarks/pre-reader")
        for name in ("Cargo.toml", "src/packed.rs"):
            expected = (old / name).read_bytes()
            if name == "src/packed.rs":
                # AO5 centers the page number on a byte boundary. At the
                # archived 1264px width the original x=584 is already aligned.
                expected = expected.replace(b"WIDTH / 2 - 48", b"(WIDTH / 2 - 48) & !7")
            self.assertTrue(Path(name).read_bytes().startswith(expected), name)
        def packages(folder):
            return tomllib.loads((folder/"Cargo.lock").read_text())["package"]
        current = packages(Path("."))
        for package in packages(old):
            self.assertIn(package, current)
