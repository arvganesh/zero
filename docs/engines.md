# Which reader should Zero use?

Research snapshot · 25 December 2026 · [Zero](../README.md)

**Use KOReader as the functional reference. Prototype native EPUB on the Mac or Linux with rbook and COSMIC Text.** Keep the page cache independent of either engine. This gives us a real reader to compare against, a path to the typography we want, and a small ARM experiment that can still run without a filesystem or allocator.

For someone who just wants to read today on a supported platform, KOReader already has wireless transfers, dictionaries, annotation, a book map and reading statistics. For someone building a new reader, its full application brings a LuaJIT runtime and several native libraries. The [KOReader README](https://github.com/koreader/koreader), [base framework](https://github.com/koreader/koreader-base) and [user guide](https://koreader.rocks/user_guide/) describe those trade-offs.

**PW7 status remains unverified.** The [Kindle platform code](https://github.com/koreader/koreader/blob/master/frontend/device/kindle/device.lua) and [release notes](https://github.com/koreader/koreader/releases) did not establish working support for the 2026 Paperwhite in this review. A generic Kindle build target alone cannot establish that. KOReader lists Linux and a macOS emulator for development. Neither the app nor its Linux packages run directly on Zero's two-task microkernel.

## Applications to try

| Project | Practical use | Platform and license |
|---|---|---|
| [KOReader](https://github.com/koreader/koreader) | Compare first open, font changes, chapter jumps, skim mode and return to reading. Use as a complete app on supported systems. | Linux and supported readers. [AGPL v3](https://github.com/koreader/koreader/blob/master/COPYING). |
| [Thorium Reader](https://github.com/edrlab/thorium-reader) | Desktop reference for EPUB contents, keyboard access, landmarks and reflow. Compare the exact same book in Zero. | macOS, Linux and Windows. Readium Desktop, [BSD 3-Clause](https://github.com/edrlab/thorium-reader/blob/develop/LICENSE). |
| [Plato](https://github.com/baskerville/plato) | Useful example of a dedicated EPUB renderer alongside MuPDF. Its list of supported devices is Kobo-specific. | Kobo. [AGPL v3 or later](https://github.com/baskerville/plato/blob/master/LICENSE-AGPLv3). |
| [calibre](https://github.com/kovidgoyal/calibre) | Companion library on the computer. Let a reader browse and download titles via OPDS, a standard catalog interface. | Desktop and [Content server](https://manual.calibre-ebook.com/server.html). Repository lists GPL v3 and other license material. |

## Engine decisions

| Candidate | What it supplies | Recommendation and constraint |
|---|---|---|
| [rbook](https://github.com/DevinSterling/rbook) + [COSMIC Text](https://github.com/pop-os/cosmic-text) | EPUB 2/3 access plus Unicode shaping, bidirectional text, font fallback and rasterization. | **First native experiment.** Implement a constrained XHTML and style adapter plus pagination. The [rbook manifest](https://github.com/DevinSterling/rbook/blob/main/Cargo.toml) lists Apache-2.0 and Rust 1.88. [COSMIC Text](https://github.com/pop-os/cosmic-text/blob/main/Cargo.toml) lists MIT or Apache-2.0 and Rust 1.89. Check the locked dependency tree on the current Rust 1.90 toolchain. |
| [Foliate-js](https://github.com/johnfactotum/foliate-js) | Browser EPUB rendering with CSS, navigation and location support. | **Browser comparison.** [MIT](https://github.com/johnfactotum/foliate-js/blob/main/package.json). The [security notes](https://github.com/johnfactotum/foliate-js/blob/main/README.md) flag same-origin and iframe limitations. Keep untrusted book markup out of the application origin. |
| [KOReader's CREngine fork](https://github.com/koreader/crengine) | Native XML, DOM and CSS layout. | **Reflow reference.** The fork's README lists GPL v2 with separate third-party terms. Review the selected revision and linked components before any reuse. |
| [MuPDF](https://github.com/ArtifexSoftware/mupdf) | Native PDF and ebook rendering. [Display lists](https://github.com/ArtifexSoftware/mupdf/blob/master/include/mupdf/fitz/display-list.h) can replay page drawing commands without re-parsing. | **Native PDF benchmark candidate.** Compare list reuse, zoom cost and peak memory. AGPL v3 or later, with commercial terms available from Artifex. |
| [PDF.js](https://github.com/mozilla/pdf.js) | Browser PDF renderer, Apache-2.0. | **Browser PDF candidate.** Limit live canvases and cancel obsolete work. Its [memory guidance](https://github.com/mozilla/pdf.js/wiki/Frequently-Asked-Questions) explains why rendering the whole book is expensive. |
| [Hayro](https://github.com/LaurenzV/hayro) | Rust PDF processing and rasterization. [MIT or Apache-2.0](https://github.com/LaurenzV/hayro/blob/main/Cargo.toml). | **Defer.** The reviewed main branch requires Rust 1.92. Upstream flags timeout, memory exhaustion and glyph caching limitations. Test under hard resource limits before accepting arbitrary PDFs. |

These are source reviews. No engine in this table was installed or timed as part of this comparison. The existing ARM benchmark renders built-in bitmap text. Its timings cannot rank EPUB parsers, PDF engines, or Kindle battery life.

## Adapter and page budget

1. **Select a passage.** Store a document fingerprint, spine item and text anchor for progress. Keep page numbers local to a particular layout. Changing font size should keep the same passage visible.
2. **Shape the visible chapter first.** Build line breaks incrementally. KOReader's [partial rendering](https://koreader.rocks/user_guide/) relies on separate EPUB fragments. Include a book containing one very long XHTML file as a separate stress case.
3. **Render into a leased buffer.** Cache by document, location, layout generation, viewport, pixel format and theme. Reject work whose generation changed before presentation. Release the slot only after the display finishes reading. Keep [the window policy](../src/cache.rs) independent of document parsing.
4. **Save work while idle.** Start with one predicted turn after a consistent step. Cancel on a jump or reversal. Test wider windows for bursts. Stop all background pagination on suspend. Let the display driver decide when partial updates produce too much ghosting.

At the [fixture size](../src/lib.rs) of 1264 × 1680, one packed monochrome frame takes 265,440 bytes. One 8-bit frame takes 2,123,520 bytes. An RGBA canvas takes 8,494,080 bytes before any device-pixel scaling. Seven RGBA canvases alone use **56.7 MiB**. Keep fewer browser surfaces and account for decoder, layout and font caches separately. Packed output preserves the current black-and-white fixture. Check grayscale antialiasing and photographs visually before choosing a production format.

## Wireless import, security and reading stats

- **Wireless.** KOReader supports a direct calibre Wi-Fi transfer and OPDS downloads. For Zero, start with reader-initiated acquisition over authenticated HTTPS. Give a companion separate read-only library credentials, opt in per session, stop Wi-Fi activity after the transfer and avoid an idle discovery loop. The [calibre server manual](https://manual.calibre-ebook.com/generated/en/calibre-server.html) states that authentication defaults to disabled. A phone upload workflow needs a separate short-lived, authenticated receiver with an explicit local confirmation.
- **Trust boundary.** Parse one read-only book in a worker with memory and time limits. A native worker should have no network, account or library access. Disable scripts and remote resources. Bound actual decompressed bytes, entry counts, image dimensions and nested content. Reject unsafe archive paths. Keep uploads outside served directories. See [W3C EPUB Reading Systems](https://www.w3.org/TR/epub-rs-33/) and [OWASP file upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).
- **Stats.** Track foreground dwell time between acknowledged user turns. Exclude prefetches, skim gestures and background time. Cap long gaps, mark the result as estimated and allow disabling tracking, clearing history and exporting local data. A chapter map can show the current passage, bookmarks and estimated reading time without a timer continuously repainting the display. KOReader's [book map and reading statistics](https://koreader.rocks/user_guide/) provide useful comparisons.

## How to pick a winner

1. Use the same redistributable books, font files, viewport, margins and hardware. Include Latin and mixed-direction text, large single and multi-chapter EPUBs, illustrations, a scanned PDF and a vector PDF. Check relevant [W3C EPUB tests](https://github.com/w3c/epub-tests) independently of speed.
2. Capture cold open to readable page, font change to stable passage and warm p50/p95 turn latency. Replay forward, backward, jump and burst traces in alternating engine order for five runs. Separate parse, layout, rasterization, conversion, queuing, handoff and visible display time. Compare engines by passage when line breaks differ.
3. Reject missing characters, stale pages, wrong resume anchors, unexpected network requests and unrecoverable parser failures. Verify full pixels only between equivalent backends. Different font engines warrant visual comparison.
4. Report memory peak, idle wakeups, unused speculative renders and bytes converted. On the same physical board measure joules per 100 turns and eight-hour standby with matched lighting, radio and temperature. Choose the lowest-energy configuration that meets the [reader budgets](../DEV_PLAN.md). Keep the simpler implementation if the difference falls inside run-to-run noise.

## Before open sourcing

Keep a pinned dependency and asset inventory with licenses, notices, font provenance and redistributable fixtures. Review final bundle contents and any copied or modified code. A process boundary is a security decision and does not settle licensing. For modified AGPL components exposed to remote users, review the corresponding-source offer in [AGPL section 13](https://github.com/koreader/koreader/blob/master/COPYING). Keep local books, account tokens, private reading logs and vendor firmware out of release archives. No Zero license was chosen here.
