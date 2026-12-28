# Change the cold reader’s library

Use [change_shelf](../qemu/change_shelf.py) to add, remove or reorder books in a **new** [cold reader profile](cold-progress.md). Your original library remains available. The two profiles are independent after the copy. This tool runs on the Mac and never connects to a Kindle.

## Try the sample library

Start with an existing three-book sample profile. If you need one, run the following command from the project directory using the [cold reader setup](cold-progress.md#read-on-this-mac). Open *The Crossing*, turn a page, bookmark it and quit with **q**.

```sh
python3 -m qemu.cold_reader --profile "$HOME/Zero Cold Samples"
```

Close the reader before copying. The following preview keeps *Windfall* and *The Crossing*, swaps their order and leaves *The Night Train* in the original profile. Choose a destination name that does not exist. Its parent directory must already exist on the Mac.

```sh
python3 -m qemu.change_shelf \
  --from-profile "$HOME/Zero Cold Samples" \
  --profile "$HOME/Zero Short Shelf" \
  --book samples/Windfall.epub --book samples/The-Crossing.epub
```

Review the matched editions, new editions and bookmark count. To create the profile, repeat the command with `--apply`. Then open the same books in the new order.

```sh
python3 -m qemu.change_shelf \
  --from-profile "$HOME/Zero Cold Samples" \
  --profile "$HOME/Zero Short Shelf" \
  --book samples/Windfall.epub --book samples/The-Crossing.epub --apply

python3 -m qemu.cold_reader --profile "$HOME/Zero Short Shelf" \
  --book samples/Windfall.epub --book samples/The-Crossing.epub
```

To return to the original library, run the first command again. Keep the EPUBs. Each profile contains reading state and optional light settings. It does not contain the books.

## Use your own EPUBs

Supply each original EPUB with `--from-book` in its original order. Omitting that option selects the bundled three-book shelf. Supply every desired EPUB with `--book` in the new order. The preview and copy use the Mac book preparation tools. They need neither QEMU nor a captured device tree. Starting the ARM32 reader still requires the simulator setup.

- The source shelf must reproduce the stored identity exactly. If a book is missing or the original layout has changed, restore the original files and font settings before copying.
- An edition matches by title, author, chapter records and all three paginated layouts. The filename can affect the displayed title when metadata is missing. A changed cover or imported excerpt alone leaves the match intact. A change to the rendered text or pagination starts a new edition.
- Identical rendered editions in one library are ambiguous. Remove one of the reported duplicates. The reader accepts up to 32 distinct editions within the 16 MiB packed shelf limit.
- An exact match carries its valid saved page, bookmark anchors, type size, night mode and opened state. The copier preserves both valid slots when present. It skips damaged peers and incomplete first saves. It rejects a source with no safe recovery decision, even for a book being removed.
- New editions start with empty slots. An edition omitted from the new shelf retains its progress only in the original profile. Existing day and night light settings follow the new shelf. This tool handles the simulated sector journal. SQLite, KOReader and separate per-book journal profiles have different formats.

## What happens on failure

The copier holds the source directory and journal locks. It checks the source again before publishing. It writes and verifies the new files inside a private temporary directory, then publishes the whole directory in one exclusive rename. An existing destination blocks the operation. A failure after rename can leave a complete destination with an unconfirmed directory sync. Keep both profiles and check the new one before relying on it. An abrupt process termination before rename may leave a hidden `.zero-shelf-*` directory. Treat it as incomplete.

## What the simulator verified

The [four-launch trial](../qemu/shelf_trial.py) uses a different two-book example to exercise a fresh book as well as a removal. The [saved results](shelf-change.json) cover 26 display submissions, 44 journal reads, seven writes and seven flushes. Each launch verified panel pixels, display staging, the journal commands and the complete 33,280-byte file. Zero made no traced MMC accesses.

| Launch | Library | Observed result |
| --- | --- | --- |
| Original | The Crossing, The Night Train | Saved page 2 in both and bookmarked it in The Crossing |
| Changed | Windfall, The Crossing | Windfall opened on page 1. The Crossing restored its bookmarked page, slept, woke and removed the bookmark on request. |
| New profile reopened | Windfall, The Crossing | The bookmark stayed removed. Neither book issued another save. |
| Original reopened | The Crossing, The Night Train | Both resumed on page 2. The original bookmark remained and the file matched its prior bytes. |

Check the archived evidence and profile handling with Python. The last command runs the ARM32 simulation with the local AO5 setup.

```sh
python3 tests/test_release_evidence.py -v
python3 -m unittest -v qemu.test_change_shelf qemu.test_cold_store qemu.test_retained
python3 -m qemu.shelf_trial
```

This tests progress on a simulated storage device. Physical power loss, on-device library changes and [independent firmware recovery](readiness.md) remain unverified.
