"""Move a saved edition between two disposable shelves and reopen both in ARM32 guests."""
import hashlib
import json
from pathlib import Path
import tempfile
import time

from . import (change_shelf, cold_reader, cold_store, cold_trial as cold, commit_trial,
               cross_display, entry_audit, high_trial, ram_shelf, retained, usb_live)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _boot(qemu, reader, profile, name, image, panels):
    with reader.boot(qemu, profile) as (args, store, folder, before):
        cold._image(store, reader.shelf, image)
        with cold._launch(args, store, folder) as (vm, uart, ram, trace):
            monitor = entry_audit.Monitor(vm, seconds=25)
            qmp = monitor.command
            cold._guard(qmp)
            if qmp("query-status")["running"]:
                raise RuntimeError("Guest ran before host validation")
            cold._check(ram, before, reader, "paused")
            console = commit_trial.Console(uart)
            qmp("cont")
            for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                          f"PASS RAM shelf records={reader.records}\n".encode()):
                console.expect(token)
            initial = [r["generation"] for r in cold_store.inspect(reader.shelf, image)]
            if len(initial) != 2:
                raise RuntimeError("Expected two distinct editions")
            for i, gen in enumerate(initial, 1):
                if gen:
                    console.expect(f"JOURNAL recovered book={i} generation={gen}\n".encode())
            frames = []
            writes = []
            ops = cold._ops(2, [], None)
            original = cold_store.as_retained(reader.shelf)
            prior = _sha(image)

            def screen(label, *, standby=False):
                result = high_trial._screen(qmp, ram, folder / "panel.ppm", asleep=standby)
                if result != panels.setdefault(label, result):
                    raise RuntimeError(f"Screen changed across shelves or launches at {label}")
                frames.append(label)

            def page(book, number, marked, label, gen=None, *, home=False):
                nonlocal image
                if gen is not None:
                    console.expect(f"JOURNAL durable book={book} generation={gen}\n".encode())
                    marks = [retained.anchor(original, book-1, number)] if marked else []
                    block = retained.encode(original, book-1, gen, number, marks=marks)
                    base = 2 * (book-1)
                    slot = base + (gen-1) % 2
                    writes.append(slot)
                    pair = [(base, 1), (base+1, 1)]
                    ops.extend(pair + [(slot, 2)] + pair)
                    offset = (slot+1) * 512
                    image = image[:offset] + block + image[offset+512:]
                mode = "Home" if home else "Read"
                console.expect(f"ROOM {mode} page={number} size=1 dark=false marks={marked} clips=0 book={book}\n".encode())
                screen(label)
                cold._image(store, reader.shelf, image)

            changed = name in ("changed", "reopen")
            seed = name == "original"
            prefix = "new" if changed else "old"
            page(1, 1 if seed or changed else 2, int(name == "rollback"), name + "-home", home=True)
            cold._check(ram, before, reader, "home")
            usb_live.tap(qmp, 229, 504)
            if name == "rollback":
                page(1, 2, 1, "marked")
            else:
                page(1, 1, 0, prefix + "-first", None if name == "reopen" else 1)
            if seed:
                usb_live.tap(qmp, 1050, 850)
                page(1, 2, 0, "plain", 2)
                usb_live.tap(qmp, 1174, 76)
                page(1, 2, 1, "marked", 3)
            console.expect(b"ROOM Library books=2 first=1 active=1 ", b"l")
            screen(name + "-library")
            uart.sendall(b"2")
            if changed:
                marks = int(name == "changed")
                page(2, 2, marks, name + "-book", home=True)
                usb_live.tap(qmp, 229, 504)
                page(2, 2, marks, "marked" if marks else "plain")
                if marks:
                    console.expect(b"POWER standby key\n", b"z")
                    screen("standby", standby=True)
                    usb_live.tap(qmp, 1050, 850)
                    console.expect(b"POWER resumed\n")
                    screen("marked")
                    usb_live.tap(qmp, 1174, 76)
                    page(2, 2, 0, "plain", 4)
            else:
                page(2, 1 if seed else 2, 0, name + "-book", home=True)
                usb_live.tap(qmp, 229, 504)
                if seed:
                    page(2, 1, 0, "removed-first", 1)
                    usb_live.tap(qmp, 1050, 850)
                page(2, 2, 0, "removed", 2 if seed else None)

            counters = {k: cold._counter(qmp, k) for k in ("reads", "writes", "flushes")}
            if counters != dict(reads=len(ops)-len(writes), writes=len(writes), flushes=len(writes)):
                raise RuntimeError("Unexpected storage operations across shelf change")
            console.expect(b"DONE micro\n", b"q")
            while qmp("query-status")["status"] != "shutdown":
                time.sleep(.01)
            qmp("quit")
            if vm.wait(timeout=5) != 0 or monitor.resets:
                raise RuntimeError("Unexpected guest exit")
            cold._check(ram, before, reader, "exit")

        high_trial._trace(trace, len(frames))
        actual = cross_display.register_writes(trace.read_bytes(), (cold.INDEX, cold.COMMAND))
        if actual != [word for slot, op in ops for word in ((cold.INDEX, slot), (cold.COMMAND, op))]:
            raise RuntimeError("Unexpected journal sector access")
        cold._image(store, reader.shelf, image)
        final = [r["generation"] for r in cold_store.inspect(reader.shelf, image)]
        return dict(initial=initial, final=final, before=prior, after=_sha(image), frames=frames,
                    slots=writes, **counters), image


def run(qemu, tree, iomem, plain, replacement, work):
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        old, new = root / "old", root / "new"
        panels, cases = {}, {}

        def build(name, data):
            folder = root / name
            folder.mkdir()
            return cold_reader.Reader.build(folder, tree, iomem, data)

        source = build("a", plain)
        target = build("b", replacement)
        if source.reader_sha256 != target.reader_sha256:
            raise RuntimeError("Reader changed between shelves")
        blank = cold_store.prepare(plain)[1]
        cases["original"], saved = _boot(qemu, source, old, "original", blank, panels)
        preview = change_shelf.change(old, source.shelf, new, target.shelf)
        if new.exists() or (old / cold_store.NAME).read_bytes() != saved:
            raise RuntimeError("Preview changed the profiles")
        summary = change_shelf.change(old, source.shelf, new, target.shelf, apply=True)
        if summary != dict(preview, published=True) or summary != dict(
                matched=1, new=1, omitted=1, saved=1, bookmarks=1, discarded_slots=0,
                light_settings=False, published=True):
            raise RuntimeError("Unexpected shelf matches")
        # The new first book is blank. The old first pair is now second.
        fresh = cold_store.prepare(replacement)[1]
        expected = fresh[:1536] + saved[512:1536] + fresh[2560:]
        if (new / cold_store.NAME).read_bytes() != expected:
            raise RuntimeError("Moved the wrong edition")
        cases["changed"], updated = _boot(qemu, target, new, "changed", expected, panels)
        cases["reopen"], check = _boot(qemu, target, new, "reopen", updated, panels)
        cases["rollback"], original = _boot(qemu, source, old, "rollback", saved, panels)
        if (check != updated or saved != original or (new / cold_store.NAME).read_bytes() != updated
                or (old / cold_store.NAME).read_bytes() != saved):
            raise RuntimeError("Restart changed a saved profile")
        images = {k: panels[k]["panel_y4"] for k in ("marked", "plain", "new-first", "removed", "standby")}
        if len(set(images.values())) != len(images):
            raise RuntimeError("Indistinguishable book or standby screens")
        return dict(simulation="passed", hardware_ready=False, physical_recovery_verified=False,
                    reader_sha256=source.reader_sha256, cold_boots=len(cases), mmc_events=0,
                    profile_bytes=len(saved), summary=summary, panels=images, cases=cases)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    a, b, c = amaro.DEMO_SHELF
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        root = Path(tmp)
        old = ram_shelf.pack(amaro.room.shelf([a, b], metrics, root))
        new = ram_shelf.pack(amaro.room.shelf([c, a], metrics, root))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), old, new, root), indent=2))
