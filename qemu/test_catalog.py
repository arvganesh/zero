"""Exercise the offline link with real sample EPUB metadata."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import amaro
from qemu import catalog, exchange


class Catalog(unittest.TestCase):
    def test_shelf(self):
        with tempfile.TemporaryDirectory() as folder:
            books = exchange.exchange(root=Path(folder), add=amaro.DEMO_SHELF)["catalog"]
            self.assertEqual(len(books), 3)
            pages = list(catalog.probe(books))
            self.assertEqual(len(pages), len(books))
            for item, book in zip(pages, books):
                pub, = item["publications"]
                self.assertEqual(pub["metadata"]["title"], book["title"])
                self.assertEqual(pub["links"][0]["href"], "books/" + book["name"])

    def test_private_data_excluded(self):
        data = catalog.page(dict(name="a #?.epub", title="Été", author="", notes="private"))
        pub, = json.loads(data)["publications"]
        self.assertEqual(pub["links"][0]["href"], "books/a%20%23%3F.epub")
        self.assertEqual(pub["metadata"], {"title": "Été"})
        self.assertNotIn(b"private", data)

    def test_too_large(self):
        with patch("qemu.catalog.subprocess.run") as run, self.assertRaises(ValueError):
            list(catalog.probe([dict(name="book.epub", title="夏"*200, author="")]))
        run.assert_not_called()
