"""Zero's data-only, per-edition EPUB notebook and local export."""
import argparse
import json
from pathlib import Path
import re
import sqlite3

LIMIT = 256 * 1024
KEYS = frozenset("page pos0 pos1 datetime datetime_updated text note chapter drawer color text_edited pageno".split())


def encode(data):
    """Validate at both boundaries. Never evaluate a KOReader sidecar."""
    def number(value, low, high):
        return type(value) in (int, float) and low <= value <= high

    def string(value):
        return isinstance(value, str) and "\0" not in value

    def anchor(value):
        return string(value) and value.startswith("/") and len(value) <= 4096

    if (not isinstance(data, dict) or set(data) != {"annotations", "face", "spacing", "weight", "left", "right"}
            or not string(data["face"]) or len(data["face"]) > 128
            or not number(data["weight"], -3, 5.5) or not number(data["spacing"], 20, 500)
            or not all(number(data[s], 0, 500) for s in ("left", "right"))
            or not isinstance(data["annotations"], list)):
        raise ValueError("Invalid EPUB layout")
    for row in data["annotations"]:
        if (not isinstance(row, dict) or row.keys() - KEYS or not anchor(row.get("page"))
                or not string(row.get("datetime")) or not number(row.get("pageno"), 1, 65535)
                or any(not string(v) for k, v in row.items() if k not in ("pageno", "text_edited"))
                or type(row.get("text_edited", False)) is not bool
                or (any(k in row for k in ("pos0", "pos1", "drawer")) and not (
                    row.get("drawer") and anchor(row.get("pos0")) and anchor(row.get("pos1"))))):
            raise ValueError("Invalid EPUB annotation")
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > LIMIT:
        raise ValueError("EPUB notebook too large")
    return raw


def export(db, fmt):
    books = []
    for value, in db.execute("SELECT value FROM reader_v1 WHERE key LIKE 'notes:%' ORDER BY key"):
        entry = json.loads(value)
        encode(entry["data"])
        rows = entry["data"]["annotations"]
        if rows:
            books.append(dict(title=entry["title"], entries=rows))
    books.sort(key=lambda b: b["title"].casefold())
    if fmt == "json":
        return json.dumps({"documents": books}, indent=2, ensure_ascii=False)

    def escape(text):
        return re.sub(r"([\\`*_{}\[\]<>#|!~])", r"\\\1", text.strip())

    lines = ["# Zero notebook", ""]
    for book in books:
        lines.extend(["## " + escape(book["title"]), ""])
        for row in book["entries"]:
            kind = "Highlight" if row.get("drawer") else "Bookmark"
            lines.extend([f"### {kind} · Page {row['pageno']}", ""])
            if row.get("text"):
                lines.extend(["> " + escape(row["text"]).replace("\n", "\n> "), ""])
            if row.get("note"):
                lines.extend([escape(row["note"]), ""])
    return "\n".join(lines)


if __name__ == "__main__":
    from .persistence import DEFAULT
    parser = argparse.ArgumentParser(description="Export saved Zero annotations to standard output.")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()
    path = args.state_dir.resolve() / "reader.sqlite3"
    if not path.is_file():
        parser.error("No Zero profile found in that directory.")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        print(export(db, args.format))
