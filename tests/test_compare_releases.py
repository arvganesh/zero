"""Small synthetic source bundles, with no vendor files or USB dependency."""
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from compare_releases import compare, tree_inventory


def bundle(rows, timestamp=0):
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, value, mode in rows:
            item = tarfile.TarInfo(name)
            item.mtime = timestamp
            item.mode = mode
            if isinstance(value, str):
                item.type = tarfile.SYMTYPE
                item.linkname = value
                archive.addfile(item)
            else:
                item.size = len(value)
                archive.addfile(item, BytesIO(value))
    return output.getvalue()


class ReleaseTests(unittest.TestCase):
    def diff(self, old, new):
        with TemporaryDirectory() as folder:
            a, b = Path(folder) / "a", Path(folder) / "b"
            a.write_bytes(bundle(old))
            b.write_bytes(bundle(new))
            return compare(a, b)

    def test_repack(self):
        rows = [("part.c", b"text", 0o644), ("alias", "part.c", 0o777)]
        result = self.diff([("parts.tar.gz", bundle(rows), 0o644)],
                           [("parts.tar.gz", bundle(rows[::-1], 5), 0o644)])
        self.assertNotEqual(result["older"]["sha256"], result["newer"]["sha256"])
        self.assertFalse(result["changed"])
        self.assertEqual(result["matching"]["parts.tar.gz"]["counts"], {"file": 1, "symlink": 1})

    def test_content_and_permissions(self):
        a = bundle([("a.c", b"a", 0o644), ("b", "elsewhere", 0o777), ("old", b"", 0o600)])
        b = bundle([("a.c", b"b", 0o755), ("b", "absent", 0o777), ("new", b"", 0o600)])
        result = self.diff([("src.tar.gz", a, 0o644), ("note", b"1", 0o644), ("x", b"", 0o600)],
                           [("src.tar.gz", b, 0o644), ("note", b"2", 0o644), ("y", b"", 0o600)])
        self.assertEqual(set(result["changed"]), {"note", "src.tar.gz"})
        self.assertEqual(set(result["added"]), {"y"})
        self.assertEqual(set(result["removed"]), {"x"})
        self.assertEqual(result["changed"]["src.tar.gz"]["entry_changes"],
                         dict(added=1, removed=1, mode=1, type=0, link_target=1,
                              file_content=1, changed_files_by_suffix={".c": 1}))

    def test_duplicate_and_bad_checksum(self):
        row = ("a", b"text", 0o644)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            tree_inventory(BytesIO(bundle([row, row])))
        data = bytearray(bundle([row]))
        data[-8] ^= 1
        with self.assertRaises(OSError):
            tree_inventory(BytesIO(data))
