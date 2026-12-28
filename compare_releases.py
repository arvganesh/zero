"""Compare published Kindle component bundles offline. Never unpack files to disk."""
import argparse
from collections import Counter
from contextlib import contextmanager
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tarfile


@contextmanager
def members(source):
    options = {"stream": True} if sys.version_info >= (3, 13) else {}
    with gzip.GzipFile(fileobj=source) as data:
        with tarfile.open(fileobj=data, mode="r|", bufsize=262144, **options) as archive:
            yield archive
        while data.read(262144):  # Check the gzip trailer even after the tar end marker.
            pass


def sha256(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(262144), b""):
        digest.update(block)
    return digest.hexdigest()


def tree_inventory(source):
    """Ignore archive order, timestamps and packager IDs. Never resolve links."""
    entries = {}
    counts = Counter()
    with members(source) as archive:
        for item in archive:
            if item.name in entries:
                raise ValueError(f"Duplicate path: {item.name}")
            if item.isfile():
                with archive.extractfile(item) as data:
                    kind, value = "file", sha256(data)
            elif item.isdir():
                kind, value = "directory", ""
            elif item.issym() or item.islnk():
                kind, value = "symlink" if item.issym() else "hardlink", item.linkname
            else:
                raise ValueError(f"Unexpected entry type: {item.name}")
            entries[item.name] = (kind, item.mode, value)
            counts[kind] += 1
    digest = hashlib.sha256()
    for name, record in sorted(entries.items()):
        digest.update(json.dumps([name, *record], separators=(",", ":")).encode("ascii") + b"\n")
    return {"counts": dict(counts), "tree_sha256": digest.hexdigest()}, entries


def inventory(path):
    components = {}
    trees = {}
    with path.open("rb") as source:
        release = {"bytes": path.stat().st_size, "sha256": sha256(source)}
        source.seek(0)
        with members(source) as archive:
            for item in archive:
                if item.isdir():
                    continue
                if not item.isfile() or item.name in components:
                    raise ValueError(f"Invalid component: {item.name}")
                with archive.extractfile(item) as data:
                    if item.name.endswith(".tar.gz"):
                        info, trees[item.name] = tree_inventory(data)
                    else:
                        info = {"file_sha256": sha256(data)}
                components[item.name] = {"mode": item.mode, **info}
    if not components:
        raise ValueError("Empty release")
    return release, components, trees


def changes(before, after):
    counts = dict(added=len(after.keys() - before.keys()),
                  removed=len(before.keys() - after.keys()),
                  mode=0, type=0, file_content=0, link_target=0)
    suffixes = Counter()
    for name in before.keys() & after.keys():
        kind, mode, value = before[name]
        new_kind, new_mode, new_value = after[name]
        if mode != new_mode:
            counts["mode"] += 1
        if kind != new_kind:
            counts["type"] += 1
        elif value != new_value:
            if kind == "file":
                counts["file_content"] += 1
                suffixes[Path(name).suffix] += 1
            else:
                counts["link_target"] += 1
    return {**counts, "changed_files_by_suffix": dict(suffixes)}


def compare(older, newer):
    old_info, old, old_trees = inventory(older)
    new_info, new, new_trees = inventory(newer)
    same = {key: old[key] for key in old if old[key] == new.get(key)}
    different = {}
    for key in (old.keys() & new.keys()) - same.keys():
        item = {"older": old[key], "newer": new[key]}
        if key in old_trees:
            item["entry_changes"] = changes(old_trees[key], new_trees[key])
        different[key] = item
    return {
        "older": old_info, "newer": new_info,
        "matching": same,
        "changed": different,
        "removed": {k: old[k] for k in old.keys() - new.keys()},
        "added": {k: new[k] for k in new.keys() - old.keys()},
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("older", type=Path)
    cli.add_argument("newer", type=Path)
    args = cli.parse_args()
    print(json.dumps(compare(args.older, args.newer), sort_keys=True, indent=2))
