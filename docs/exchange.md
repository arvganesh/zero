# Exchange books on a Mac

From the Zero project directory, use Python 3.11 or newer. The default exchange folder is **Zero Library** in your home folder. The first command copies the selected local EPUBs. The second lists the catalog. The third opens that folder in Zero's native reader.

```sh
python3 -m qemu.exchange --add samples/*.epub
python3 -m qemu.exchange
python3 amaro.py reader --library "$HOME/Zero Library"
```

To choose a different local folder, pass the same path to **--root** for exchange and **--library** for the reader. Use **--json** for a catalog of filenames, titles, authors, byte sizes and SHA-256 digests. Zero reads up to 32 EPUBs from the top level. Relaunch the reader after adding books.

```sh
python3 -m qemu.exchange --root "$HOME/Books" --add "$HOME/Downloads/My Book.epub" --json
python3 amaro.py reader --library "$HOME/Books" --ko
```

## Import behavior

- Select trusted, unencrypted local EPUB files up to 200 MiB each. Exchange checks the ZIP mimetype, container and package metadata. Full EPUB support, combined book size and page limits are checked separately by the reader.
- Exchange never follows links in a book or starts the reader. It rejects URL inputs, symlinks, special files and paths under `/Volumes`. Keep files in a local Mac folder.
- Identical file bytes under another name are skipped. Different contents under an existing name stop the import. Rename the incoming copy to keep both editions.
- Files are staged privately on the same filesystem. All inputs are checked before publication. Each completed file is installed atomically without replacing an existing name. An interruption during publication can leave a subset installed. Rerun the same command to add the remainder.

## Save a private snapshot

```sh
python3 -m qemu.exchange --export
python3 -m qemu.exchange --root "$HOME/Books" --export --state-dir "$HOME/Zero test profile"
```

**The export includes notes and progress from the entire selected profile**, even for books outside the folder. Exchange opens the existing [profile](persistence.md) read-only and creates a new `Zero-export-…Z.json` in the exchange folder. The unencrypted file has owner-only permissions. Keep it private.

- `catalog` lists EPUBs currently in the folder.
- `documents` contains the existing Zero notebook export, including saved quotes, notes and KOReader bookmarks.
- `progress` maps edition IDs to saved native and KOReader page positions. Native bookmarks use the saved layout. Titles appear when available from a notebook. Edition IDs include pagination, so they differ from the catalog's file hashes.

The snapshot is for reading and analysis. Keep the original SQLite profile to resume reading. Exchange only manages Mac files. The separate [USB Ethernet trial](usb-books.md) sends a prepared shelf into the simulated ARM32 reader. Physical USB storage still needs device integration.

Run `python3 qemu/test_exchange.py -v` for local tests with temporary folders and profiles.

## Back up and reopen a profile

To keep a restorable copy before trying a different build, use a new destination folder. Close Zero first for the latest saved changes. A backup taken while Zero is open includes only committed data.

```sh
python3 -m qemu.exchange --backup "$HOME/Zero Backup"
python3 -m qemu.exchange --state-dir "$HOME/Zero Backup" --backup "$HOME/Zero Restored"
python3 amaro.py reader --ko --state-dir "$HOME/Zero Restored" --library "$HOME/Zero Library"
```

The first command copies the current profile. The second preserves that backup and creates a working copy. The third opens the working copy with the specified books. Use your own library path and omit `--ko` for the native reader.

The backup includes [front light settings](front-light.md) when present. Zero checks that file separately and publishes the database last. Close Zero before copying to keep the two snapshots in sync. The SQLite backup contains saved reading positions, bookmarks, notes, collection membership, preferences, statistics and local paths. It is private and unencrypted. Keep EPUB files separately. Before publishing, Zero checks database integrity, settings, progress, notebooks, recent books, collections and reading logs, including books outside the current library. It checks the form of saved paths without opening those files. The reader checks page bounds when it loads each edition. A destination that already exists is refused. This is a reader profile backup only. It cannot restore Kindle firmware.
