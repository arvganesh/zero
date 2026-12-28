"""Read an ARM32 progress snapshot with no disk, then reopen the original normally."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import tempfile
import time
from unittest.mock import patch

from . import (cold_reader, cold_store, cold_trial as cold, commit_trial, cross_display,
               entry_audit, high_trial, journal, light_profile, light_trial, ram_shelf,
               retained_trial, usb_live)


def _stamp(profile):
    result = {}
    for item in [profile, *profile.iterdir()]:
        st = item.stat()
        result[item.name] = (st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns,
                             st.st_ctime_ns, None if item == profile else item.read_bytes())
    return result


@contextmanager
def _full(profile):
    sync = journal._sync
    target = (profile / cold_store.NAME).stat()

    def refuse(fd):
        if os.path.samestat(os.fstat(fd), target):
            raise OSError(errno.ENOSPC, "Simulated journal storage full")
        sync(fd)

    with patch.object(journal, "_sync", refuse):
        yield


def _launch(qemu, tree, iomem, plain, root, profile, frozen):
    with tempfile.TemporaryDirectory(dir=root) as sub, cold_reader.session(
            qemu, Path(sub), tree, iomem, plain, profile, read_only=frozen) as (reader, boot):
        args, store, folder, before = boot
        if frozen and (store is not None or any(x in args for x in ("-drive", "-blockdev", "-add-fd"))):
            raise RuntimeError("Snapshot opened storage")
        with cold._launch(args, store, folder) as (vm, uart, memory, trace):
            monitor = entry_audit.Monitor(vm, seconds=35)
            qmp = monitor.command
            if frozen:
                if qmp("query-block") or qmp("query-named-block-nodes"):
                    raise RuntimeError("Expected no virtual media in recovery")
            else:
                cold._guard(qmp)
            if qmp("query-status")["running"]:
                raise RuntimeError("Unexpected early startup")
            cold._check(memory, before, reader, "paused")
            console = commit_trial.Console(uart)
            qmp("cont")
            for token in (b"PASS EL0 translation", b"PASS ARM32 SVC", b"PASS AO5 timer=13000000",
                          f"PASS RAM shelf records={reader.records}\n".encode()):
                console.expect(token)
            if frozen:
                console.expect(b"JOURNAL read-only snapshot books=2\n")
            console.expect(b"JOURNAL recovered book=1 generation=3\n")
            frames = {}
            count = 0

            def screen(label, light=light_trial.DAY, asleep=False):
                nonlocal count
                digest = light_trial._capture(qmp, memory, folder / "panel.ppm", light, asleep).hex()
                count += 1
                if digest != frames.setdefault(label, digest):
                    raise RuntimeError("Unexpected screen after wake")

            def tap(x, y):
                usb_live.tap(qmp, x, y)

            console.screen(2, 1, name="Home")
            screen("home")
            cold._check(memory, before, reader, "home")
            tap(229, 504)
            console.screen(2, 1)
            screen("bookmarked")
            start = high_trial.FRAMES - high_trial.RAM
            marked = memory[start:start + cross_display.SIZE]
            if frozen:
                tap(1174, 76)
                console.screen(2)
                screen("removed")
                tap(1050, 850)
                console.screen(3)
                screen("next")
                console.expect(b"POWER standby key\n", b"z")
                screen("standby", (0, 0), True)
                tap(1050, 850)
                console.expect(b"POWER resumed\n")
                screen("next")
                tap(678, 74)
                console.expect(b"LIGHT brightness=17 warmth=14 dark=false\n")
                screen("controls")
                tap(636, 1204)
                console.expect(b"LIGHT brightness=24 warmth=0 dark=false\n")
                screen("daylight", (24, 0))
                tap(636, 1540)
                console.screen(3)
                screen("next", (24, 0))
                console.expect(b"ROOM Library books=2 first=1 active=1 ", b"l")
                screen("library", (24, 0))
                console.expect(b"ROOM Home page=1 size=1 dark=false marks=0 clips=0 book=2\n", b"2")
                screen("second", (24, 0))
                tap(229, 504)
                console.expect(b"ROOM Read page=1 size=1 dark=false marks=0 clips=0 book=2\n")
                screen("second-open", (24, 0))
            elif any(cold._counter(qmp, name) for name in ("writes", "flushes")):
                raise RuntimeError("Normal reopen saved unexpected state")
            cold._check(memory, before, reader, "wake")
            console.expect(b"DONE micro\n", b"q")
            while qmp("query-status")["status"] != "shutdown":
                time.sleep(.01)
            qmp("quit")
            if vm.wait(timeout=5) or monitor.resets:
                raise RuntimeError("Unexpected reader reset or exit")
            cold._check(memory, before, reader, "exit")
        high_trial._trace(trace, count)
        if frozen and re.search(rb"addr 0x0*110ff[0-9a-f]{3} ", trace.read_bytes(), re.I):
            raise RuntimeError("Snapshot accessed the simulated journal controller")
        if len(set(frames.values())) != len(frames):
            raise RuntimeError("Missing visible change")
        return dict(reader_sha256=reader.reader_sha256, frames=frames, screens=count,
                    journal_writes=0, mmc_events=0, disks=int(not frozen)), marked


def run(qemu, tree, iomem, plain, work):
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp).absolute()
        profile = root / "state"
        writable = cold_reader.Reader.build(root, tree, iomem, plain)
        _, empty = cold_store.prepare(plain)
        blocks = retained_trial._blocks(cold_store.as_retained(writable.shelf))
        seed, image = cold._case(qemu, writable, profile, ("saved", 0, [1, 2, 3], None), empty, blocks, {})
        light_profile.save(profile, light_trial.SAVED)
        stamp = _stamp(profile)
        with _full(profile):
            try:
                with cold_store.open_store(profile, writable.shelf):
                    raise RuntimeError("Writable startup ignored sync failure")
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
            snapshot, a = _launch(qemu, tree, iomem, plain, root, profile, True)
        if _stamp(profile) != stamp:
            raise RuntimeError("Snapshot changed source files")
        reopened, b = _launch(qemu, tree, iomem, plain, root, profile, False)
        if (_stamp(profile) != stamp or (profile / cold_store.NAME).read_bytes() != image
                or reopened["reader_sha256"] != writable.reader_sha256):
            raise RuntimeError("Unexpected changes to the original reader or journal")
        # The title bar changes to show the warning. All reading content,
        # page location and bookmark pixels must otherwise agree.
        changed = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        if not changed or any(not (30 <= i // 1272 < 120 and 300 <= i % 1272 < 660) for i in changed):
            raise RuntimeError("Expected only the saving warning to change")
        return dict(simulation="passed", hardware_ready=False, physical_recovery_verified=False,
                    original_sync_refused=True, original_unchanged=True, restored_page=2, restored_bookmarks=1,
                    generation=3, changed_caption_pixels=len(changed), wake_restored=True,
                    cold_boots=3, seed=seed, snapshot=snapshot, reopened=reopened)


if __name__ == "__main__":
    import amaro
    _, metrics = amaro.room.fonts(amaro.OUT)
    with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
        plain = ram_shelf.pack(amaro.room.shelf(amaro.DEMO_SHELF[:2], metrics, Path(tmp)))
        print(json.dumps(run(amaro.QEMU, amaro.LIVE_DTB.read_bytes(),
                             amaro.LIVE_DTB.with_name("iomem.txt").read_text(), plain, tmp), indent=2))
