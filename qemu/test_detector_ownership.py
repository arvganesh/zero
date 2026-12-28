"""Execute the guest's MAX20342 service on the host with fake volatile accesses."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent


class DetectorOwnership(unittest.TestCase):
    def test_guest_transfers(self):
        source = (HERE.parent / "src/bin/detector.rs").read_text()
        # Exclude only the ARM reader-side SVC client. Compile idle(),
        # receive(), and service() as shipped, substituting the volatile imports.
        driver, boundary, _ = source.partition("pub(super) fn standard_port")
        self.assertTrue(boundary)
        imports = "use core::{\n    arch::asm,\n    ptr::{read_volatile, write_volatile},\n};"
        self.assertEqual(driver.count(imports), 1)
        driver = driver.replace(imports, "use super::{read_volatile, write_volatile};")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "detector.rs").write_text(driver)
            shutil.copyfile(HERE / "detector_ownership.rs", root / "check.rs")
            subprocess.run(["rustc", "--edition=2024", "--test", "-Dwarnings", "check.rs",
                            "-o", "check"], cwd=root, check=True, timeout=60)
            subprocess.run([root / "check"], cwd=root, check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
