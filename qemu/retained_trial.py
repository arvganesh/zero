"""Prove that Zero itself recovers reading state after a simulated watchdog reset."""
import hashlib
import json
from pathlib import Path
import tempfile

from . import fault_trial, ram_shelf, retained, slot_map, slot_trial, usb_live

CASES = {"first_cut": 1, "bookmark_saved": 3, "turn_cut": 4}


def _variants(atlas):
    # Test-only builds, with one hard stop in each. No special commands or
    # fault switches are present in the recovery reader.
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        fault_trial._stage(root)
        source = root / "src/bin/room_journal.rs"
        original = source.read_bytes()
        for name, generation in CASES.items():
            source.write_bytes(original)
            anchor = ("// Retained readback confirmed." if generation == 3 else
                      "// Retained payload reached 64 bytes.")
            fault_trial._replace(source, anchor, f"""if next.generation == {generation} {{
                unsafe {{
                    ({slot_trial.MARK:#x} as *mut u32).write_volatile({slot_trial.STALLED:#x});
                    core::arch::asm!("dsb sy", "2: b 2b", options(noreturn));
                }}
            }}""")
            yield name, fault_trial._compile(root, atlas, features="high-ram").read_bytes()


def _blocks(shelf):
    """Read all three page anchors from the source book, independent of the guest."""
    anchor = retained.anchor(shelf, 0, 2)
    if anchor[1] != 2:
        raise ValueError("Unexpected bookmark anchor")
    return [retained.encode(shelf, 0, gen, page, marks=[anchor] if gen >= 3 else [])
            for gen, page in enumerate((1, 2, 2, 3, 2), 1)]


class Progress:
    def __init__(self, shelf, name):
        self.shelf = shelf
        self.cut = CASES[name]
        self.recovered = self.cut != 1
        one, two, three, four, five = _blocks(shelf)
        rest = bytes(retained.SIZE - 1024)
        self.before = {
            1: one[:64] + bytes(960),
            3: three + two,
            4: three + bytes(4) + four[4:64] + two[64:],
        }[self.cut] + rest
        self.after = (five + four if self.recovered else three + two) + rest
        self.frames = []

    def check(self, stage, bank):
        if stage == "paused":
            expected, generation = bytes(retained.SIZE), 0
        elif stage in ("late", "home"):
            expected, generation = self.before, 3 if self.recovered else 0
        elif stage in ("wake", "exit"):
            expected, generation = self.after, 5 if self.recovered else 3
        else:
            raise ValueError("Unknown retention checkpoint")
        if bank != expected:
            raise RuntimeError(f"Unexpected progress bytes at {stage}")
        rows = retained.inspect(self.shelf, bank)
        if (rows[0]["generation"] != generation or any(r["generation"] for r in rows[1:])
                or generation and (rows[0]["page"], rows[0]["saved"]) != (2, 1)):
            raise RuntimeError("Unexpected recovered edition or bookmark")

    @staticmethod
    def _saved(console, gen, key=b""):
        console.expect(f"JOURNAL retained book=1 generation={gen}\n".encode(), key)

    def start(self, console, capture):
        self.frames.append(capture())
        for gen, key in enumerate((b"r", b"n", b"b", b"n"), 1):
            if gen == self.cut and gen != 3:
                console.uart.sendall(key)
                return
            self._saved(console, gen, key)
            if gen == self.cut:
                return
            console.screen(1 if gen == 1 else 2, int(gen == 3))
            self.frames.append(capture())

    def stalled(self, capture):
        # The display completed before the journal write began. The last
        # visible page may be one ahead of the last published checkpoint.
        self.frames.append(capture())
        if len({frame["panel_y4"] for frame in self.frames}) != self.cut + 1:
            raise RuntimeError("Trial displayed a stale frame")

    def resume(self, qmp, console, capture):
        def tap(x, y, page, marks, gen):
            usb_live.tap(qmp, x, y)
            if gen:
                self._saved(console, gen)
            console.screen(page, marks)
            return capture()

        if not self.recovered:
            first = tap(229, 504, 1, 0, 1)
            if first != self.frames[1]:
                raise RuntimeError("First page changed on retry")
            return [first, tap(1050, 850, 2, 0, 2), tap(1174, 76, 2, 1, 3)]

        restored = tap(229, 504, 2, 1, None)
        if restored != self.frames[3]:
            raise RuntimeError("Recovered bookmark differs from the trial display")
        third = tap(1050, 850, 3, 1, 4)
        if self.cut == 4 and third != self.frames[4]:
            raise RuntimeError("Retried page differs from the interrupted turn")
        back = tap(140, 850, 2, 1, 5)
        if back != restored:
            raise RuntimeError("Bookmark lost after a page turn")
        return [third, back]


def run(qemu, tree, iomem, shelf, work):
    import amaro
    if (retained.START, retained.SIZE) != (slot_trial.BANK, slot_trial.BANK_END - slot_trial.BANK):
        raise ValueError("Mismatched journal window")
    shelf = retained.prepare(bytes(shelf))
    count = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
    atlas, _ = amaro.room.fonts(amaro.OUT)
    reader = amaro.compile_micro("high-ram", atlas=atlas, offline=True)
    fallback = slot_map.prepare(tree, iomem, shelf, reader)
    images = dict(_variants(atlas))
    variants = {key: slot_map.prepare(tree, iomem, shelf, elf) for key, elf in images.items()}
    if len({raw[:2 << 20] for raw in [fallback, *variants.values()]}) != len(CASES) + 1:
        raise RuntimeError("Missing distinct diagnostic images")
    tree = bytes(tree).ljust(slot_trial.TREE_SIZE, b"\0")
    padded = shelf.ljust(ram_shelf.CAPACITY, b"\0")
    cases = {}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        rom = slot_trial._rom(root, fallback, tree, padded)
        original = rom.read_bytes()
        for name, trial in variants.items():
            attempt = Progress(shelf, name)
            inputs = slot_trial._inputs("page_stall", tree, padded, fallback, {"normal": trial})
            with tempfile.TemporaryDirectory(dir=root) as folder:
                try:
                    row = slot_trial._case(qemu, Path(folder), rom, count, "page_stall", inputs,
                                           progress=attempt)
                except Exception as error:
                    error.add_note(f"Retained progress trial {name}")
                    raise
            if rom.read_bytes() != original:
                raise RuntimeError("Recovery ROM changed")
            cases[name] = dict(**row, recovered_generation=3 if attempt.recovered else 0,
                               final_generation=5 if attempt.recovered else 3,
                               interrupted_generation=None if attempt.cut == 3 else attempt.cut,
                               matched_bookmark=attempt.recovered, bank_verified_bytes=retained.SIZE)
    return dict(simulation="passed", hardware_ready=False, cold_persistence_verified=False,
                reader_sha256=hashlib.sha256(reader).hexdigest(), records=count,
                candidates={key: hashlib.sha256(elf).hexdigest() for key, elf in images.items()},
                storage_devices=0, mmc_events=0, host_reload=False, start=retained.START,
                cases=cases)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        payload = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF, metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), payload, root),
                         indent=2))
