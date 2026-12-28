# A native reader extension on ARM32

The [chapter counter](../runtime/chapter.lua) runs in both readers. Open a book in
Zero to see the counter in the center of the footer. Open it in the optional
KOReader service to see the same counter in the upper right. It excludes the
current page, with separate labels for the last page of a chapter and the end of
the book. Each engine supplies its own screen pages. Changing the font size can
change the count.

## Execution paths

* **Zero** runs [a small Lua 5.1 bytecode interpreter](../src/bin/room_runtime.rs)
  inside the unprivileged ARM32 reader. The VM takes its inputs from the active
  page layout and the next spine item's start record. The program is built into
  the reader image. It needs no Linux service, Lua installation, allocator,
  floating point, or new kernel interface.
* **KOReader** runs the source file directly with LuaJIT in the ARM64 Linux
  simulator service. Its adapter passes the current page, next TOC tick, and
  document page count. The signed result travels in shared word 8 under the
  same sequence counter as the pixels. An early frame without a document
  leaves the counter blank.

A chapter means a spine item in the native importer and a TOC entry in
KOReader. When there is no later boundary, the end of the book is used.
Different boundaries or pagination can produce different counts for the same
EPUB.

## Runtime contract

The chunk accepts three one-based integers via `...`. A next start of zero
means there is no further chapter. Results are the number of pages left, -2
at the end of the book, or -1 for invalid input. The host hides the label
on a VM fault.

The [build tool](../runtime/compile.py) extracts the original 32-bit instruction
words and exact signed integer constants from a stripped Lua 5.1 chunk. The
checked-in [Rust table](../runtime/chapter.rs) makes normal builds reproducible
without a Lua compiler. Only built-in code can run. EPUB files supply data.

The interpreter permits 16 registers and 128 instructions per invocation. It
supports MOVE, LOADK, integer ADD/SUB/MUL, JMP, EQ/LT/LE, fixed-count VARARG
and a single return value. Reads of unset registers, bad indices, overflow,
unsupported operations and exhaustion of the instruction budget stop the
extension. This is a first shared application feature. Full KOReader still
depends on Linux, LuaJIT, native rendering libraries, files, timers and input.
The VM has no tables, closures, module system, standard library, FFI or JIT.

## Verify from the project directory

The first test group only needs Rust. The optional parity check needs
Python 3, LuaJIT and a little-endian 64-bit Lua 5.1 compiler named
`luac5.1`. It checks that the compiled table is current and compares 13,680
page and chapter combinations with the source running under LuaJIT.

```sh
mkdir -p target
rustc --edition 2024 --test runtime/test.rs -o target/runtime-tests
target/runtime-tests
target/runtime-tests --ignored
```

After editing the script, run `python3 runtime/compile.py`, review the
generated table and rerun both test groups. The [reading room](reading-room.md)
tests also inspect real QEMU scanout for the native footer before and after
reflow and for the KOReader toolbar after a page turn.

```sh
python3 qemu/test_room.py ReadingRoom.test_navigation
INKLAB_TEST_KO=1 python3 qemu/test_room.py ReadingRoom.test_koreader
```
