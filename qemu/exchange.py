"""Copy explicit local EPUBs into a Zero library and export a private profile snapshot."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import tempfile
import time
import unicodedata
from xml.etree import ElementTree
import zipfile
import zlib

from . import insights, light_profile, notebook, persistence

DEFAULT = Path.home() / "Zero Library"
MAX_BOOK = 200 << 20


def local(path, *, file=False):
    """Accept normal Mac paths, never URLs, device nodes or mounted volumes."""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:/|^//", str(path)):
        raise ValueError("Expected a local filesystem path, not a URL")
    path = Path(path).expanduser().absolute()
    if path.is_symlink():
        raise ValueError(f"Symlink refused: {path.name}")
    path = path.resolve()
    if any(path.is_relative_to(d) for d in ("/dev", "/Volumes", "/Network", "/net")):
        raise ValueError("Use a local Mac folder outside mounted volumes and device directories")
    if file and not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a regular file: {path.name}")
    return path


def metadata(path):
    """Read bounded ZIP metadata only. Never extract files or follow content URLs."""
    def read(key, limit):
        info = archive.getinfo(key)
        if info.file_size > limit or info.flag_bits & 1:
            raise ValueError("Oversize or encrypted metadata")
        return archive.read(info)

    def xml(key):
        text = read(key, 2 << 20).decode("utf-8-sig")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ValueError("Unsupported XML declarations")
        return ElementTree.fromstring(text)

    try:
        with zipfile.ZipFile(path) as archive:
            if read("mimetype", 64) != b"application/epub+zip":
                raise ValueError("Invalid EPUB mimetype")
            container = xml("META-INF/container.xml")
            opf = container.find(".//{*}rootfile")
            if opf is None:
                raise ValueError("Missing package path")
            package = xml(opf.attrib["full-path"])
            if package.tag.split("}")[-1] != "package" or package.find("{*}spine") is None:
                raise ValueError("Missing EPUB package or spine")
            title = package.findtext(".//{*}title") or ""
            author = package.findtext(".//{*}creator") or ""
            return " ".join(title.split())[:200], " ".join(author.split())[:160]
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, ValueError,
            zlib.error, EOFError) as error:
        raise ValueError(f"Invalid or unsupported EPUB metadata: {error}") from error


def describe(path, name):
    size = path.stat().st_size
    if not 0 < size <= MAX_BOOK:
        raise ValueError(f"Expected an EPUB up to 200 MiB: {name}")
    title, author = metadata(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(name=name, title=title, author=author, size=size, sha256=digest)


def snapshot(directory, *, for_backup=False):
    # Keep the profile's edition identifiers separate from file digests.
    # Pagination contributes to the former. The shelf only saves paths in
    # display order and IDs in recency order, so they must not be zipped.
    db_path = local(Path(directory) / "reader.sqlite3", file=True)
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        session = persistence.Session(db)
        if for_backup:
            # Exercise the reader's recent-list and collection checks, even
            # without a current shelf. Moved books can be reselected later.
            session.attach_shelf(b"")
            paths = session.shelf.get("paths", [])
            if (not isinstance(paths, list) or len(paths) > 32
                    or any(not isinstance(p, str) or "\0" in p or not Path(p).is_absolute()
                           for p in paths)):
                raise ValueError("Invalid book selection in reader profile")
        documents = json.loads(notebook.export(db, "json"))["documents"]
        progress = {}
        for key, value in db.execute("SELECT key, value FROM reader_v1 ORDER BY key"):
            if for_backup and key.startswith("log:"):
                # Include statistics and vocabulary from books off the shelf.
                insights.record(json.loads(value))
                continue
            if not re.fullmatch(r"(?:ko:)?[a-f0-9]{64}\.\d+", key):
                continue
            edition = key.removeprefix("ko:")
            book = progress.setdefault(edition, {})
            note = session.get("notes:" + edition, None)
            if note:
                book["title"] = note["title"]
            position = json.loads(value)
            if key.startswith("ko:"):
                persistence.ko_record(position)
                page, total, font, _ = position
                book["koreader"] = dict(page=page, total=total, font=font)
            else:
                if not persistence.valid(position, [65535] * 3):
                    raise ValueError("Invalid saved native progress")
                page, layout, opened, count, *marks = position
                book["native"] = dict(page=page, layout=layout, opened=bool(opened),
                                      bookmarks=[marks[i*3 + layout] for i in range(count)])
        return dict(documents=documents, progress=progress)


def exchange(root=DEFAULT, add=(), state_dir=None):
    """Preflight the batch, then publish each complete file without replacing any name."""
    root = local(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    catalog, skipped = [], []
    names, digests = set(), {}
    for path in sorted(root.iterdir()):
        if path.suffix.lower() == ".epub":
            item = describe(local(path, file=True), path.name)
            catalog.append(item)
            names.add(unicodedata.normalize("NFC", path.name).casefold())
            digests[item["sha256"]] = path.name
    if len(catalog) > 32:
        raise ValueError("Zero supports up to 32 books per library")
    pending = []
    report = dict(catalog=catalog, skipped=skipped, added=[])
    if not add and state_dir is None:
        return report
    with tempfile.TemporaryDirectory(prefix=".zero-", dir=root) as temp:
        for source in add:
            source = local(source, file=True)
            if source.suffix.lower() != ".epub" or source.stat().st_size > MAX_BOOK:
                raise ValueError(f"Expected a local .epub up to 200 MiB: {source.name}")
            staged = Path(temp) / "import"
            with source.open("rb") as src, staged.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            item = describe(staged, source.name)
            digest = item["sha256"]
            if digest in digests:
                skipped.append(dict(name=source.name, existing=digests[digest]))
                staged.unlink()
                continue
            key = unicodedata.normalize("NFC", source.name).casefold()
            if key in names:
                raise ValueError(f"Different EPUB already named {source.name}. Rename the new copy.")
            if len(catalog) >= 32:
                raise ValueError("Zero supports up to 32 books per library")
            names.add(key)
            digests[digest] = source.name
            catalog.append(item)
            report["added"].append(source.name)
            stage = staged.rename(Path(temp) / digest)
            pending.append((stage, root / source.name))
        catalog.sort(key=lambda item: item["name"])
        if state_dir is not None:
            data = snapshot(state_dir)
            name = datetime.now(timezone.utc).strftime("Zero-export-%Y%m%d-%H%M%S-%fZ.json")
            export = Path(temp) / name
            export.write_text(json.dumps(dict(catalog=catalog, **data), indent=2,
                                         ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
            pending.append((export, root / name))
            report["export"] = name
        for staged, dest in pending:
            staged.chmod(0o600)
            os.link(staged, dest)  # Same filesystem, atomic, fails if destination exists.
    return report


def backup(directory, destination):
    """Publish a runnable profile copy without touching an existing destination."""
    source = local(Path(directory) / "reader.sqlite3", file=True)
    dest = local(destination)
    if dest.exists():
        raise FileExistsError("Choose a new folder for the profile backup")
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        copy = Path(staging) / "reader.sqlite3"
        deadline = time.monotonic() + 30

        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError("The reader profile is busy. Close Zero and retry.")

        with (closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original,
              closing(sqlite3.connect(copy)) as target):
            original.backup(target, pages=256, progress=progress)
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Profile database integrity check failed")
        snapshot(staging, for_backup=True)
        copy.chmod(0o600)
        # Validate both records before publishing anything. Link the database
        # last so an interrupted backup cannot look like a complete profile.
        staged = Path(staging) / light_profile.NAME
        if os.path.lexists(source.with_name(light_profile.NAME)):
            light_profile.save(staging, light_profile.load(source.parent))
        dest.mkdir(mode=0o700)
        linked = None
        try:
            if staged.exists():
                os.link(staged, dest / staged.name)
                linked = dest / staged.name
            os.link(copy, dest / copy.name)
        except OSError:
            try:
                if linked is not None and os.path.samestat(linked.lstat(), staged.stat()):
                    linked.unlink()
                dest.rmdir()  # Never remove files placed there by another process.
            except OSError:
                pass
            raise
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="Local library (default: ~/Zero Library)")
    parser.add_argument("--add", type=Path, nargs="+", action="extend", default=[], metavar="EPUB")
    parser.add_argument("--export", action="store_true", help="Export all profile notes and progress")
    parser.add_argument("--backup", type=Path, metavar="NEW_FOLDER", help="Copy a complete reader profile")
    parser.add_argument("--state-dir", type=Path, help="Existing Zero profile for --export or --backup")
    parser.add_argument("--json", action="store_true", help="Print machine-readable catalog")
    args = parser.parse_args()
    if args.state_dir and not (args.export or args.backup):
        parser.error("--state-dir requires --export or --backup")
    if args.backup and (args.root or args.add or args.export or args.json):
        parser.error("--backup can only be combined with --state-dir")
    try:
        if args.backup:
            dest = backup(args.state_dir or persistence.DEFAULT, args.backup)
            print(f"Private profile copied to {dest} (EPUB files are separate)")
            print(f"python3 amaro.py reader --ko --state-dir {shlex.quote(str(dest))}")
            return
        args.root = args.root or DEFAULT
        result = exchange(args.root, args.add, (args.state_dir or persistence.DEFAULT) if args.export else None)
    except (ValueError, OSError, sqlite3.Error, TypeError, KeyError, AttributeError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    for item in result["catalog"]:
        print(f"{item['name']}  {item['title']}  {item['author']}".rstrip())
    for item in result["skipped"]:
        print(f"Skipped duplicate {item['name']} (already stored as {item['existing']})")
    print(f"{len(result['catalog'])}/32 books, {len(result['added'])} added")
    root = args.root.expanduser().absolute()
    if "export" in result:
        print(f"Private export saved to {root / result['export']}")
    if result["catalog"]:
        print(f"python3 amaro.py reader --library {shlex.quote(str(root))}")


if __name__ == "__main__":
    main()
