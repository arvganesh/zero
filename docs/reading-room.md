# Reading on the Zero microkernel

Launch [Zero Reader](../Zero-Reader.command) or run `python3 amaro.py reader --ko`. Tap a cover or **Start reading**. Zero handles the shelf, controls, touch and panel on CPU 0. KOReader lays out each book in a temporary ARM64 Linux environment. On Apple Silicon it can use hardware acceleration. Running without `--ko` uses the native ARM32 text reader. Both run in the AO5 simulator.

The [battery indicator](power.md) mirrors the Mac battery in the simulator. A dash indicates an unavailable reading. Use the [book inbox](exchange.md) to add EPUBs and export your profile.

The separate [Return to stock rehearsal](guest-return.md) has a touch confirmation screen. Only the dedicated Bellatrix4 test build exposes it.

## Screens from the simulator

| Home | Library | KOReader |
| --- | --- | --- |
| ![Zero home](room/ko-home.png) | ![Library with KOReader progress](room/ko-library.png) | ![KOReader page 3](room/ko-page3.png) |
| [Native reading](room/reading.png) | [Reading preferences](room/type.png) | [KOReader menu](room/ko-menu.png) |

[Reading controls](room/zero-controls.png) · [Layout](room/zero-layout.png) · [Search results](room/zero-results.png) · [Dark mode](room/zero-night.png) · [Home after switching books](room/ko-other-home.png)

[Search this book](room/zero-search.png) · [Choose a collection](room/library-membership.png) · [Save a word](room/stats-hold.png) · [Reading stats](room/stats-restored.png)

## Pick a book

Double-click [Zero-Reader.command](../Zero-Reader.command) in Finder. Select one or more EPUBs and click **Open Library**. The dialog starts in the samples folder. Hold Command to select several files. Cancel closes the launcher without booting a guest.

Home shows your most recently selected book above three tappable covers. Tap a cover to open the book. **Library** and **View all** open the full list. With KOReader enabled, tap any row to start reading immediately. In native mode, select the row and tap **Read**. With just one EPUB, Home shows chapter shortcuts below the book instead.

In Library, choose **All books**, **Reading** or **Unread**. Reading includes books you have started in either engine. Tap **Recent** to sort alphabetically and **Title A–Z** to switch back. Swipe left or right for more books.

## Try it on this Mac

Run from the project directory with the [AO5 prerequisites](../qemu/README.md), Python 3.11+, Clang, pkg-config, FreeType and local Georgia and Arial fonts. The local font atlas is built under target. To choose different TTF files set INKLAB_SERIF, INKLAB_SERIF_BOLD, INKLAB_SANS and INKLAB_SANS_BOLD. The default DTB is the private hardware capture outside this repository.

```sh
python3 amaro.py reader --ko
python3 amaro.py reader --ko --pick
python3 amaro.py reader --ko --library samples
python3 amaro.py reader --book samples/The-Crossing.epub
```

The first three commands enable KOReader. The default loads six optional plugins for gestures, profiles, statistics, vocabulary, reading timers and automatic page turns. To include all upstream plugins, run `python3 amaro.py reader --ko --all-plugins`. Both options use the same core EPUB engine and local notebook. Plugins run in temporary storage and do not gain network access.

With no file options, Zero reopens your previous shelf. On first launch or with `--samples`, you get three original stories, *The Crossing*, *The Night Train* and *Windfall*. The first run needs curl and macOS tar. It downloads the pinned [KOReader Linux ARM64 release](https://github.com/koreader/koreader/releases/tag/v2026.07.1), Alpine kernel and Debian runtime packages when absent. The builder verifies each SHA-256 before use. Only downloaded packages are cached by the service builder. The book image and service filesystem live in a temporary directory. If an upstream artifact changes, the loader stops. Review the new release before changing a digest.

Choose **trusted, unencrypted EPUBs**. The Mac importer looks for an embedded raster cover and generates an illustration for books without a usable cover. Zero includes regular EPUB files at the top level, sorted by filename. An explicit `--book` goes first. The shelf holds up to 32 volumes and 16,384 card records including three text layouts. Each book must pass the native EPUB importer. The service image must fit 200 MiB including KOReader. The two kernels share a simulated board without an isolation boundary. QEMU has no network adapter in this configuration.

## Reading with KOReader

Tap the **book title** at the top of the screen to open [Zero’s reading controls](room/zero-controls.png). Tap the page above the controls to dismiss them. The thin bar under the title shows book progress. The counter on the right shows pages left in the chapter. Tap the left arrow or **Zero** to return home.

| Action | Touch | Terminal |
| --- | --- | --- |
| Open book | Tap a cover, Read or Resume | r or k |
| Turn pages | Tap the sides of the page or swipe | n, p |
| Reading controls | Tap the book title | t |
| Jump | Tap or drag along the progress line in the controls, or use previous and next chapter | |
| Contents | Choose Contents | c |
| Text size | Tap A– or A+ repeatedly without closing the panel | - or + |
| [Page layout](room/zero-layout.png) | Choose a typeface, line spacing, margins and weight. Watch the page change, then tap Done | a |
| Reading stats | Check time remaining, review saved words or jump to their passages | i |
| [Focus](room/zero-focus.png) | Choose Layout, then Focus to set the toolbar and page turns | u |
| [Search](room/zero-results.png) | Type on the touch keyboard. Choose Find all for excerpts or Previous and Next to step through matches | f |
| Navigation | Book map shows chapter boundaries. Page grid shows thumbnails | g, w |
| Contrast | Tap Dark mode or Light mode | d |
| KOReader bookmarks | Choose Bookmark or Saved. From Home, tap Notebook | b, j |
| Full KOReader menu | Choose More, or tap the top of the page under the title | m |
| Native renderer | Choose Text view | v |
| Home | Tap Zero | h |
| [Brightness and warmth](front-light.md) | Tap the sun on Home or choose Light in the book controls | L |
| [Standby](power.md) | Tap Sleep on Home or in the reading controls. Tap the panel to wake | z, then a navigation key to wake |
| Quit | Close the window | q |

Long-press a word or hold and drag across a passage. Choose **Highlight** or **Add note**. Tap an existing highlight to edit it. **Saved** shows the number of items in this book. Tap one to return to its passage. The page number follows text reflow. To use a local StarDict dictionary, keep its index and data files beside its metadata and run the following command.

```sh
python3 amaro.py reader --ko --dictionary "/path/to/English.ifo"
```

With a dictionary loaded, select a word and tap **Dictionary**. No dictionary is bundled. The selection menu hides online actions because the service runs offline. The extra KOReader menus may still contain actions that need a network or other resources.

Zero prepares the featured book while Home is visible. This does not mark it as read. Other titles reuse the running renderer, so switching books skips the old service restart. Choose books from Zero’s shelf. Use **Zero** at the top left to return from any book.

### Full screen and page turns

Tap the book title, then **Layout → Focus**. Set the toolbar to **Pinned** for a permanent title and chapter counter. Choose **Auto hide** to show the toolbar briefly when opening a book or closing the panel. It disappears after four seconds or on a page turn. **Full screen** hides it as soon as you close the panel. Both modes give KOReader the [full 1272 × 1696 page](room/zero-full.png), including the space normally used by the status bar. A change in page count is normal.

When the title is hidden, **tap the top edge** to bring the controls back. Tap **Zero** to return home. You can also press **t** for controls or **h** for Home.

Choose which side to tap and which direction to swipe for the next page. The opposite side or direction goes back. Set either gesture to **Off** to prevent accidental turns. With both off, use **n** and **p** in the terminal or the progress line in the reading controls. These [preferences](persistence.md#focus-preferences) apply across books.

## Native reading and library

On Home, **Library** and **View all** open the shelf. Use **Aa** to configure native reading. Native chapters, notebook entries and highlights open in the text reader, which has its own pagination and bookmarks. In the terminal, press **l** to browse, **v** to read the native version and **h** to return. In native reading use **c** for contents, **b** for a bookmark and **j** for the notebook.

Use `--koreader highlights.json` for an optional [KOReader JSON export](https://github.com/koreader/koreader/blob/master/plugins/exporter.koplugin/target/json.lua) for the first book. Only unique normalized quotes from a matching title are attached. Ambiguous matches are skipped. No sidecar code runs on the host. These imported highlights are a snapshot.

The [local profile](persistence.md) saves separate reading positions for both engines. Native bookmarks and the KOReader notebook survive a restart. The KOReader profile includes typeface, size, weight, side margins and line spacing. Other advanced preferences are session-local. Choose `--no-state` for a temporary session. Keep original EPUBs outside the simulator.

### When the native reader cannot load a book

If the running reader cannot read its storage, shelf, book header or required page, choose **Retry** or press **r**. A successful retry resumes loading. If the same error returns, choose **Quit** or press **q** and reopen the library from its source EPUBs. A failed screen sends no reading-position checkpoint.

Run `python3 qemu/test_native_faults.py -v` on macOS with the [QEMU prerequisites](../qemu/README.md) and the usual native reader fonts. This test uses a synthetic device tree, a generated book and disposable card files. It loads the reader directly so the missing-card case reaches the application. The normal [simulator ROM](../qemu/boot.md) needs its card to load the kernel and can stop earlier.

The test checks missing and malformed media, a failed first page and a healthy book. It also injects a one-time read error on the shelf sector, checks the error screen, taps **Retry** and confirms that Home appears. QEMU’s SD model reports host read failures on stderr. The guest can detect invalid record contents, but the model does not forward every host error as a controller error. These checks cover the simulator and make no claim about physical recovery.

## How the service works

On Apple Silicon, the launcher looks for a system `qemu-system-aarch64` with Hypervisor.framework support and `fdtput`. With both available, Zero boots the ARM32 AO5 guest as usual. A second QEMU process runs the same pinned Linux image, KOReader and local EPUBs using HVF. Both processes map a private, temporary 1 GiB sparse file. The ARM32 kernel and reader use the low portion. Linux takes the upper 864 MiB except for a 4 MiB mailbox reserved in its generated device tree at guest address `0x46000000`. This maps to the same file offset as AO5 `0x50000000`. A watcher stops the companion on UI exit, including abrupt shutdown. The two guests share trusted simulator memory. This setup does not model PW7 execution speed.

Use `ZERO_ACCEL=off python3 amaro.py reader --ko` to force the original software-only path. In this mode the simulator ROM loads the card and launches a secondary CPU via PSCI. The service uses a separate device tree and 512 MiB starting at 0x60000000. After the service starts, the ROM routes peripheral interrupts to Zero. CPU 1 uses its banked timer. The native default build leaves the service disabled.

The control area starts at 0x50000000 in simulated RAM. An AArch64 helper inside the disposable Linux guest maps this region using the guest's /dev/mem. The Mac and Kindle are never opened as raw devices. Control words carry the startup flag, selected volume, frame sequence, touch consumer and producer cursors, active volume, exit notice, current page and chapter counter. Words 9–12 protect the page count, font size and length of a document position under a sequence counter. Words 20–29 carry layout, saved count, page marker, notebook sequence and length, readiness and processed input count. Word 30 holds the Focus settings and word 31 reports the rendered height. The bounded JSON notebook starts at 0x50220000, past the largest frame. Word 128 starts the returned position and word 256 starts the requested position. A 64-entry ring at word 64 carries touch packets and reading commands. Zero subtracts the 96-pixel toolbar when forwarding touches in Pinned mode. The Lua adapter translates the events to the SDL backend's input format. The upstream EPUB engine draws a 1272 × 1600 or 1272 × 1696 grayscale surface at offset 4096. Zero submits a frame only when the sequence is even and unchanged after copying. It waits on input or a 20 ms virtual timer while KOReader is visible. The position buffers use aligned 32-bit reads and writes because a variable-length copy can fault on the mapped device region.

## Verification

```sh
python3 amaro.py check
python3 qemu/test_scheduler.py -v
python3 qemu/test_power.py -v
INKLAB_TEST_KO=1 python3 qemu/test_persistence.py -v
python3 qemu/test_room.py -v
INKLAB_TEST_KO=1 python3 qemu/test_focus.py -v
INKLAB_TEST_KO=1 python3 qemu/test_organize.py -v
INKLAB_TEST_KO=1 python3 qemu/test_insights.py -v
INKLAB_TEST_KO=1 python3 qemu/test_room.py -v
```

Set `ZERO_CHECK_LATENCY=1` on Apple Silicon with acceleration enabled to enforce the one-second first-open and 200 ms switch and reopen budgets in `test_room.py`.

The tests print elapsed time from the first Home tap to a reading frame, a reopen of the same book, and switches via a library row and a cover. Times include QEMU input and guest rendering. They exclude launching the simulator, e-paper refresh on physical hardware and any time spent looking at Home. The warm reopen checks the page pixels again.

On this Apple Silicon Mac, headless testing with the three sample books gave the following results. The six default plugins were enabled. The current book starts preparing as Home appears. First open includes a PNG capture. Switch timings stop at the reading frame report and the test checks page pixels separately. Different books, settings and host load can change these numbers.

| Action | Earlier software build | Accelerated service |
| --- | ---: | ---: |
| Tap immediately after Home | 3.36 s | 99 ms |
| Reopen the book already in memory | 9 ms | 13 ms |
| Switch using Library | 910 ms | 68 ms |
| Switch back using a cover | 780 ms | 74 ms |

On a separate fresh launch, tapping a different cover before Zero prepared that title took 70 ms. The test then turned to page 2 and verified a changed screen.

The first command exercises the original board path. The last command tests both readers with QMP touch and saves guest screenshots under target/amaro/room-screens. Tests use three independent EPUBs and a six-entry pagination fixture. The Mac picker is compiled and its selection and cancellation responses are simulated. The KOReader test observes pages 1, 2 and 3, opens its menu, launches the second book, then compares the restored page 3 against the earlier pixels. The native tests cover jacket selection, filters, empty results, pagination, alphabetical order, bookmarks, reflow, highlights, night mode and shutdown.

## Scope

The quick controls target frequent EPUB tasks from the [KOReader guide](https://koreader.rocks/user_guide/#L1-whatcanyoudo). The tests cover the bundled EPUBs on the simulator. Full hardware boot, PDF and comic workflows, online sync and third-party plugin compatibility are outside this test.

## Organize your library

Tap **Title or author**, type part of a name on the touch keyboard and tap **Search**. The search respects the current collection and reading filter. It ignores case and common accents, so “Garcia” finds “García”. Tap **×** to clear the search.

- Tap the **star** beside a book to save or remove a favorite. Tap **Favorites** to see the starred books.
- Tap **•••** beside a book to check or uncheck collections. **+ New collection** creates a group and adds that book. Tap **Done** when finished.
- Tap **Collections** in the footer to open a group. **Edit** lets you rename or delete it. Deleting a collection keeps the books and their reading progress.
- **History** shows books you have started on this shelf in recent order. **Library** returns to all books.

The [local profile](persistence.md) remembers favorites, up to eight collections and your reading progress across restarts and file renames. Collection names and search terms accept up to 24 English letters, digits and spaces. Searches are temporary. Use `--no-state` for a session without profile reads or writes.

Run `INKLAB_TEST_KO=1 python3 qemu/test_organize.py -v` to exercise the touch controls and a cold restart with a temporary profile.
