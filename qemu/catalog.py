"""Round-trip local shelf metadata over Zero's private, in-process TCP probe."""
import argparse
import json
from pathlib import Path
import subprocess
from urllib.parse import quote

from qemu import exchange

MANIFEST = Path(__file__).resolve().parents[1] / "net" / "Cargo.toml"


def page(book):
    metadata = {"title": book["title"]}
    if book["author"]:
        metadata["author"] = [{"name": book["author"]}]
    link = {"rel": "http://opds-spec.org/acquisition", "type": "application/epub+zip",
            "href": "books/" + quote(book["name"], safe="")}
    payload = {"metadata": {"title": "Zero"},
               "publications": [{"metadata": metadata, "links": [link]}]}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > 512:
        raise ValueError(f"Metadata exceeds 512-byte probe limit for {book['name']}")
    return data


def probe(books):
    pages = [page(book) for book in books]
    for data in pages:
        received = subprocess.run(
            ["cargo", "run", "--offline", "--locked", "--quiet", "--manifest-path",
             str(MANIFEST), "--example", "catalog"], input=data,
            stdout=subprocess.PIPE, check=True, timeout=60).stdout
        if received != data:
            raise ValueError("Catalog response changed during transfer")
        yield json.loads(received)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="An existing local EPUB folder")
    args = parser.parse_args()
    try:
        if not args.folder.is_dir():
            parser.error("Choose an existing directory")
        for result in probe(exchange.exchange(root=args.folder)["catalog"]):
            print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")
