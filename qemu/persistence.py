"""Host persistence for the native ARM32 reader. No writable guest disk."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys

from . import notebook, insights

# Reuse existing profiles without moving files or changing edition keys.
_SUPPORT = Path.home() / "Library/Application Support"
_OLD = _SUPPORT / "InkLab"
DEFAULT = _OLD if (_OLD / "reader.sqlite3").is_file() else _SUPPORT / "Zero"
KO = b"ZEROKO1"


def ko_record(value):
    """Plain data only. No executable KOReader sidecar crosses the boundary."""
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError("Invalid KOReader location")
    page, total, font, anchor = value
    if (not all(type(n) is int for n in value[:3]) or not 1 <= page <= total <= 65535
            or not 12 <= font <= 255 or not isinstance(anchor, str) or len(anchor) > 512
            or any(c not in "0123456789abcdef" for c in anchor)):
        raise ValueError("Invalid KOReader position")
    data = bytes.fromhex(anchor)
    if data and (not data.startswith(b"/") or b"\0" in data):
        raise ValueError("Invalid KOReader anchor")
    return struct.pack("<7sHHBH", KO, page, total, font, len(data)) + data

MAGIC = b"INKSAVE1"
VIEW = b"INKVIEW1"
LIBRARY = b"ZEROLIB1"


def catalog_record(catalog, ids):
    """Eight fixed name slots, then a collection mask and favorite flag per edition."""
    if not isinstance(catalog, dict):
        raise ValueError("Invalid library data")
    names, books = catalog.get("names"), catalog.get("books")
    if not (isinstance(names, list) and len(names) == 8 and isinstance(books, dict)):
        raise ValueError("Invalid collections")
    payload, mask, seen = bytearray(LIBRARY), 256, set()
    for slot, name in enumerate(names):
        if (not isinstance(name, str) or len(name) > 24 or name != name.strip()
                or not name.isascii() or any(c != " " and not c.isalnum() for c in name)
                or name.lower() in seen):
            raise ValueError("Invalid collection name")
        if name:
            mask |= 1 << slot
            seen.add(name.lower())
        payload.extend(name.encode().ljust(24, b"\0"))
    if any(type(flags) is not int or flags & ~mask for flags in books.values()):
        raise ValueError("Invalid library membership")
    for key in ids:
        payload.extend(struct.pack("<H", books.get(key, 0)))
    return bytes(payload)



@contextmanager
def profile(directory):
    """Open a private local profile, or bypass storage entirely."""
    if directory is None:
        yield None
        return
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "reader.sqlite3")
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS reader_v1 (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        yield Session(db)
    finally:
        db.close()


def valid(position, counts):
    """One native page, type size, opened flag, mark count and triples."""
    if not isinstance(position, list) or not 4 <= len(position) <= 4 + 48 * 3:
        return False
    if any(type(n) is not int or n < 0 for n in position):
        return False
    p, size, opened, saved, *marks = position
    return (size < 3 and 1 <= p <= counts[size] and opened <= 1 and len(marks) == 3 * saved
            and all(1 <= v <= counts[i % 3] for i, v in enumerate(marks)))


def edition(path, volume):
    # Separate EPUB revisions and changed pagination, independent of pathname,
    # shelf order, imported clips and cover rendering.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(128 * 1024), b""):
            digest.update(chunk)
    header = volume[0][1]
    counts = struct.unpack_from("<3H", header, 12)
    digest.update(header[12:18])
    start = 1 + sum(struct.unpack_from("<2H", header, 8))
    for _, page in volume[start:start + sum(counts)]:
        digest.update(struct.pack("<I", len(page)))
        digest.update(page)
    return digest.hexdigest(), counts


def focus_flags(value):
    if type(value) is not int or not 0 <= value < 64 or any(
            (value >> n) & 3 == 3 for n in (0, 2, 4)):
        raise ValueError("Invalid reading controls in reader profile")
    return value


class Session:
    def __init__(self, db):
        self.db = db
        self.focus = focus_flags(self.get("focus", 0))
        self.ids = []
        self.paths = []
        self.titles = []
        self.counts = []
        self.order = []
        self.shelf = self.get("shelf", {})
        if not isinstance(self.shelf, dict):
            raise ValueError("Invalid shelf in reader profile")
        settings = self.shelf.get("settings", [0, 0, 0])
        if not (isinstance(settings, list) and len(settings) == 3
                and all(type(n) is int and 0 <= n <= limit for n, limit in zip(settings, (1, 1, 2)))):
            raise ValueError("Invalid settings in reader profile")
        self.dark, self.az, self.filter = settings

    def get(self, key, default):
        row = self.db.execute("SELECT value FROM reader_v1 WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO reader_v1 VALUES (?,?)", (key, json.dumps(value)))

    def previous_books(self):
        paths = self.shelf.get("paths", [])
        if not isinstance(paths, list) or len(paths) > 32:
            raise ValueError("Invalid book selection in reader profile")
        for name in paths:
            if not isinstance(name, str) or not Path(name).is_absolute() or not Path(name).is_file():
                raise ValueError("Saved book unavailable. Select the library again or use --samples.")
        return [Path(name) for name in paths]

    def attach_book(self, path, volume):
        key, counts = edition(path, volume)
        # Duplicate copies on a shelf have independent state in occurrence order.
        key = f"{key}.{sum(other.startswith(key) for other in self.ids)}"
        self.ids.append(key)
        self.titles.append(volume[0][1][18:].split(b"\0", 1)[0].decode())
        self.paths.append(str(path.resolve()))
        self.counts.append(counts)
        position = self.get(key, None)
        location = self.get("ko:" + key, None)
        if position is None and location is None:
            return
        header = volume[0][1]
        if len(header) > 2048:
            raise ValueError("Volume header overlaps reader checkpoints")
        if position is not None:
            if not valid(position, counts):
                raise ValueError("Invalid saved position for this edition")
            p, size, opened, saved, *marks = position
            payload = struct.pack(f"<8sHBBB{len(marks)}H", MAGIC, p, size, opened, saved, *marks)
            header = header.ljust(2048, b"\0") + payload
        if location is not None:
            header = header.ljust(3072, b"\0") + ko_record(location)
        volume[0] = (0, header)

    def attach_shelf(self, header):
        recent = self.shelf.get("recent", [])
        if not isinstance(recent, list) or len(recent) > 32 or any(type(k) is not str for k in recent):
            raise ValueError("Invalid recent books in reader profile")
        self.order = list(dict.fromkeys(self.ids.index(k) for k in recent if k in self.ids))
        self.order.extend(i for i in range(len(self.ids)) if i not in self.order)
        header = header.ljust(128, b"\0") + MAGIC + bytes([self.dark, self.az, self.filter, *self.order])
        catalog = self.get("catalog", None)
        if catalog is not None:
            header = header.ljust(256, b"\0") + catalog_record(catalog, self.ids)
        return header

    def organize(self, line):
        if len(line) > 64:
            raise ValueError("Oversized library update")
        _, action, index, value = line.rstrip(b"\r\n").split(b" ", 3)
        if not index.isdigit():
            raise ValueError("Invalid library index")
        i = int(index)
        with self.db:
            catalog = self.get("catalog", dict(names=[""] * 8, books={}))
            books = catalog["books"]
            if action == b"name" and i < 8 and value:
                if value == b"-":
                    # Also clear membership for books currently off the shelf.
                    catalog["books"] = {k: v & ~(1 << i) for k, v in books.items() if v & ~(1 << i)}
                    value = b""
                catalog["names"][i] = value.decode("ascii")
            elif action == b"book" and i < len(self.ids) and value.isdigit():
                if int(value):
                    books[self.ids[i]] = int(value)
                else:
                    books.pop(self.ids[i], None)
            else:
                raise ValueError("Invalid library update")
            catalog_record(catalog, self.ids)
            self.put("catalog", catalog)

    def notebook(self, index):
        entry = self.get("notes:" + self.ids[index], None)
        return notebook.encode(entry["data"]) if entry else None

    def consume(self, line):
        """Commit a complete state frame before exposing the following ROOM line."""
        if line.startswith(LIBRARY + b" "):
            if line.endswith(b"\n"):
                self.organize(line)
            return True
        if line.startswith(b"ZEROFOCUS1 "):
            if not line.endswith(b"\n"):
                return True
            raw = line[11:-1]
            if not raw.isdigit() or len(raw) > 2:
                raise ValueError("Invalid reading controls checkpoint")
            flags = focus_flags(int(raw))
            with self.db:
                self.put("focus", flags)
            self.focus = flags
            return True
        if line.startswith(b"ZEROLOG1 "):
            return insights.consume(self, line)
        if line.startswith(b"ZERONOTES1 "):
            if not line.endswith(b"\n"):
                return True
            _, index, raw = line.split(b" ", 2)
            if len(raw) > notebook.LIMIT + 2 or not index.isdigit() or int(index) >= len(self.ids):
                raise ValueError("Invalid EPUB notebook checkpoint")
            i = int(index)
            data = json.loads(raw.decode())
            notebook.encode(data)
            with self.db:
                self.put("notes:" + self.ids[i], dict(title=self.titles[i], data=data))
            return True
        if not line.startswith((MAGIC + b" ", VIEW + b" ", KO + b" ")):
            return False
        if not line.endswith(b"\n"):
            return True  # Interrupted serial write. Keep the prior transaction.
        tag, *tokens = line.split()
        if tag == KO:
            if len(tokens) != 5 or len(line) > 580:
                raise ValueError("Malformed KOReader checkpoint")
            anchor = tokens.pop().decode("ascii")
        if len(line) > 1024 or any(not t.isdigit() or len(t) > 5 for t in tokens):
            raise ValueError("Malformed reader checkpoint")
        values = list(map(int, tokens))
        with self.db:
            if tag == KO:
                i, page, total, font = values
                if i >= len(self.ids):
                    raise ValueError("Invalid KOReader book")
                location = [page, total, font, "" if anchor == "-" else anchor]
                ko_record(location)
                self.put("ko:" + self.ids[i], location)
                self.order.remove(i)
                self.order.insert(0, i)
            elif tag == VIEW:
                if len(values) != 2 or values[0] > 1 or values[1] > 2:
                    raise ValueError("Invalid library settings")
                self.az, self.filter = values
            else:
                if len(values) < 6:
                    raise ValueError("Incomplete reader checkpoint")
                i, p, size, opened, dark, saved, *marks = values
                position = [p, size, opened, saved, *marks]
                if i >= len(self.ids) or dark > 1 or not valid(position, self.counts[i]):
                    raise ValueError("Invalid reader checkpoint")
                if self.get(self.ids[i], None) != position:
                    self.put(self.ids[i], position)
                self.dark = dark
                self.order.remove(i)
                self.order.insert(0, i)
            shelf = dict(paths=self.paths, recent=[self.ids[i] for i in self.order],
                         settings=[self.dark, self.az, self.filter])
            if self.shelf != shelf:
                self.put("shelf", shelf)
                self.shelf = shelf
        return True


def run(args, state):
    # QEMU continues to own stdin and its terminal mode. Only stdout is piped.
    with subprocess.Popen(args, stdout=subprocess.PIPE) as vm:
        try:
            for line in vm.stdout:
                if line.rstrip(b"\r\n") == b"ERROR display unconfirmed":
                    raise RuntimeError("Display refresh failed. The reader stopped before confirming this frame.")
                if state is None or not state.consume(line):
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
            if vm.wait():
                raise subprocess.CalledProcessError(vm.returncode, args)
        finally:
            if vm.poll() is None:
                vm.terminate()
