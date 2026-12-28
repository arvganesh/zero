"""Carry reading progress to a new cold-reader shelf while keeping the original."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from stock.arm32 import private_file
from . import cold_store as store, journal, light_profile, ram_shelf, retained


def _keys(shelf):
    _, books = retained._layout(store.as_retained(shelf), True)
    return [key for _, key, _ in books]


def transfer(source, image, destination):
    """Bind complete, matching slots to a new shelf. All inputs are immutable."""
    states = store.inspect(source, image)
    old = {key: i for i, key in enumerate(_keys(source))}
    keys = _keys(destination)
    result = bytearray(store.SIZE)
    result[:store.HEADER] = store._header(destination[store._ID])
    moved, saved, bookmarks, ignored = 0, 0, 0, 0
    for index, key in enumerate(keys):
        if key not in old:
            continue
        src = old[key]
        state = states[src]
        moved += 1
        saved += int(state["generation"] != 0)
        bookmarks += state["saved"]
        for slot, generation in enumerate(state["slots"]):
            offset = store.HEADER + slot * journal.BLOCK
            start = offset + src * retained.PAIR
            data = image[start:start + journal.BLOCK]
            if generation is None:
                # A valid pair may include a torn record or a foreign peer.
                ignored += int(any(data))
                continue
            pos = offset + index * retained.PAIR
            result[pos:pos + journal.BLOCK] = data

    # Both the source and the new image must pass normal cold-launch checks.
    for key, actual in zip(keys, store.inspect(destination, result), strict=True):
        if key in old and actual != states[old[key]]:
            raise ValueError("Reading state changed while moving an edition")
        if key not in old and actual["generation"]:
            raise ValueError("Unexpected progress in a new edition")
    return bytes(result), dict(matched=moved, new=len(keys) - moved, omitted=len(old) - moved,
                               saved=saved, bookmarks=bookmarks, discarded_slots=ignored)


def _absent(parent, name):
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError("Choose a new profile name. Destination already exists")


def _stage(parent, destination, files, verify):
    # Publish the entire profile in one no-replace rename. Source and parent
    # directories stay pinned while the new records are synced and checked.
    name = ".zero-shelf-" + secrets.token_hex(12)
    os.mkdir(name, mode=0o700, dir_fd=parent)
    with ExitStack() as stack:
        directory = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent)
        stack.callback(os.close, directory)
        identity = os.fstat(directory)
        staged = {}
        published = False
        try:
            journal._private(identity, 0o700)
            store._lock(directory)
            for leaf, data in files.items():
                fd = os.open(leaf, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR, 0o600,
                             dir_fd=directory)
                stack.callback(os.close, fd)
                staged[leaf] = fd
                journal._private(os.fstat(fd), 0o600)
                if os.pwrite(fd, data, 0) != len(data):
                    raise OSError("Incomplete profile write")
                journal._sync(fd)
            os.fsync(directory)
            for leaf, fd in staged.items():
                info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
                journal._private(info, 0o600)
                if (private_file._snapshot(info) != private_file._snapshot(os.fstat(fd))
                        or os.pread(fd, len(files[leaf]) + 1, 0) != files[leaf]):
                    raise OSError("Profile readback failed")
            verify()
            if (not os.path.samestat(identity, os.stat(name, dir_fd=parent, follow_symlinks=False))
                    or set(os.listdir(directory)) != files.keys()):
                raise ValueError("Temporary profile changed")
            store._publish(parent, name, destination)
            published = True
            try:
                os.fsync(parent)
            except OSError as exc:
                raise OSError("Profile published but directory sync failed. Keep both profiles and check the new one.") from exc
            if not os.path.samestat(identity, os.stat(destination, dir_fd=parent, follow_symlinks=False)):
                raise ValueError("Destination profile changed")
        finally:
            if not published:
                for leaf, fd in staged.items():
                    if os.path.samestat(os.fstat(fd), os.stat(leaf, dir_fd=directory, follow_symlinks=False)):
                        os.unlink(leaf, dir_fd=directory)
                if os.path.samestat(identity, os.stat(name, dir_fd=parent, follow_symlinks=False)):
                    os.rmdir(name, dir_fd=parent)


def change(old_folder, old_shelf, new_folder, new_shelf, *, apply=False):
    """Preview or publish a new sibling or independent private profile."""
    if type(apply) is not bool:
        raise ValueError("Expected an explicit boolean for profile creation")
    source = journal._local_path(old_folder)
    target = journal._local_path(new_folder)
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError("Choose separate, non-nested profile paths")
    with store._source(source, old_shelf) as (directory, image, light, check_source), ExitStack() as stack:
        *parts, name = private_file._parts(target)
        parent, edges = private_file._walk(stack, parts)
        local = {os.fstat(directory).st_dev, Path.home().stat().st_dev, Path("/").stat().st_dev}
        if any(info.st_dev not in local or os.path.samestat(info, os.fstat(directory))
               for _, _, info in edges):
            raise ValueError("Choose a separate local destination outside the source")
        _absent(parent, name)
        updated, summary = transfer(old_shelf, image, new_shelf)

        def verify():
            private_file._check_ancestry(edges)
            check_source()

        verify()
        if apply:
            files = {store.NAME: updated}
            if light is not None:
                files[light_profile.NAME] = light_profile._encode(light)
            _stage(parent, name, files, verify)
        return dict(**summary, light_settings=light is not None, published=apply)


def main():
    import amaro
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--from-profile", type=Path, required=True, help="Existing cold reader profile")
    parser.add_argument("--from-book", type=Path, action="append", help="Repeat in original order, default sample shelf")
    parser.add_argument("--profile", type=Path, required=True, help="New profile inside an existing local directory")
    parser.add_argument("--book", type=Path, action="append", required=True, help="Repeat in the new order")
    parser.add_argument("--apply", action="store_true", help="Create the profile. Default is preview only")
    opts = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _, metrics = amaro.room.fonts(folder)

            def pack(books):
                plain = ram_shelf.pack(amaro.room.shelf(books, metrics, folder))
                return store.prepare(plain)[0]

            report = change(opts.from_profile, pack(opts.from_book or amaro.DEMO_SHELF),
                            opts.profile, pack(opts.book), apply=opts.apply)
        print("New profile created." if opts.apply else "Preview only. Use --apply to create this profile.")
        print(f"{report['matched']} matched, {report['new']} new, {report['omitted']} kept only in the original profile.")
        print(f"Books with progress {report['saved']}  |  Bookmarks {report['bookmarks']}")
        if report["light_settings"]:
            print("Includes day and night light preferences.")
        if report["discarded_slots"]:
            print(f"Skipped {report['discarded_slots']} incomplete or invalid records.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
