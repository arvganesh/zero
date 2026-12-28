"""Run Zero with guest-managed checkpoints on a private simulated device."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
import errno
import hashlib
import mmap
import os
import struct
from pathlib import Path
import subprocess
import sys
import tempfile

from . import battery, cold_store, frontlight, frozen_shelf, light_profile, ram_shelf, slot_map, slot_trial


@dataclass(frozen=True)
class Reader:
    shelf: bytes
    records: int
    reader_sha256: str
    rom: Path
    inputs: slot_trial.Inputs
    light: int | None = None
    read_only: bool = False

    @classmethod
    def build(cls, root, tree, iomem, plain, *, mac_battery=False, light=None, snapshot=None):
        import amaro
        shelf, _ = cold_store.prepare(plain)
        read_only = snapshot is not None
        if read_only:
            shelf = frozen_shelf.pack(shelf, snapshot)
        atlas, _ = amaro.room.fonts(amaro.OUT)
        profile = "sim-read-only" if read_only else "sim-journal"
        reader = amaro.compile_micro(profile, atlas=atlas, offline=True)
        fallback = slot_map.prepare(tree, iomem, shelf, reader, store=not read_only, read_only=read_only)
        records = (len(shelf) - ram_shelf.HEADER) // ram_shelf.PAGE
        tree = bytes(tree).ljust(slot_trial.TREE_SIZE, b"\0")
        padded = shelf.ljust(ram_shelf.CAPACITY, b"\0")
        rom = slot_trial._rom(root, fallback, tree, padded,
                              gauge=battery.sample() if mac_battery else None, light=light)
        # The synthetic ROM starts its known reader with no trial request.
        inputs = slot_trial.Inputs(tree, padded, fallback, bytes(slot_trial.SIZE), bytes(16))
        return cls(shelf, records, hashlib.sha256(reader).hexdigest(), rom, inputs, light, read_only)

    @contextmanager
    def boot(self, qemu, directory):
        """Prepare fresh, private RAM for each launch. Keep only the journal."""
        if self.read_only != (directory is None):
            raise ValueError("Only a writable reader accepts a journal directory")
        with tempfile.TemporaryDirectory(dir=self.rom.parent) as tmp:
            folder = Path(tmp).absolute()
            ram = folder / "ram"
            before = slot_trial._seed(ram, self.inputs)
            media = nullcontext() if self.read_only else cold_store.open_store(directory, self.shelf)
            with media as store:
                args = [qemu, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                        "-nodefaults", "-nic", "none", "-no-reboot", "-bios", self.rom,
                        "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                        + str(ram).replace(",", ",,") + ",share=on"]
                if store is not None:
                    args.extend(store.qemu_args())
                if self.light is not None:
                    frontlight.attach(args, self.light, high=True)
                yield args, store, folder, before


@contextmanager
def monitor(folder, *, interval=30):
    """Use the existing private RAM. A paused or parked ROM gets no updates."""
    offset = slot_trial.ACTIVE - slot_trial.RAM + battery.OFFSET
    record = slot_trial.SCRATCH - slot_trial.RAM
    launched = bytes(16) + struct.pack("<4I", 1, 1, 1, slot_trial.RESCUE)
    with (folder / "ram").open("r+b") as stream, mmap.mmap(
            stream.fileno(), 4, offset=offset) as word:
        def ready():
            return os.pread(stream.fileno(), len(launched), record) == launched

        with battery.refresh(word, interval=interval, ready=ready):
            yield


@contextmanager
def session(qemu, root, tree, iomem, plain, profile, *, read_only=False, mac_battery=False):
    """Lock the original until the reader exits. Never pass snapshot source descriptors."""
    with ExitStack() as stack:
        image = None
        if read_only:
            bound, _ = cold_store.prepare(plain)
            image, word = stack.enter_context(cold_store.snapshot(profile, bound))
            directory = None
        else:
            directory, word = (frontlight.preferences(profile) if profile.exists()
                               else (profile, light_profile.DEFAULT))
        reader = Reader.build(root, tree, iomem, plain, mac_battery=mac_battery, light=word, snapshot=image)
        boot = stack.enter_context(reader.boot(qemu, None if read_only else profile))
        _, _, folder, _ = boot
        if mac_battery:
            stack.enter_context(monitor(folder))
        if not read_only:
            stack.enter_context(frontlight.watch(folder / "ram", directory, word, high=True))
        yield reader, boot


def main():
    import amaro
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True, help="Private directory for this exact shelf")
    parser.add_argument("--book", type=Path, action="append", help="EPUB in shelf order, repeat for more")
    parser.add_argument("--headless", action="store_true", help="Use terminal input only")
    parser.add_argument("--read-only", action="store_true",
                        help="Read an existing profile without saving progress or light changes")
    parser.add_argument("--mac-battery", action="store_true",
                        help="Show the Mac battery and enable low-battery standby in this simulator")
    opts = parser.parse_args()
    try:
        _, metrics = amaro.room.fonts(amaro.OUT)
        with tempfile.TemporaryDirectory(dir=amaro.OUT) as tmp:
            root = Path(tmp).absolute()
            plain = ram_shelf.pack(amaro.room.shelf(opts.book or amaro.DEMO_SHELF, metrics, root))
            with session(amaro.QEMU, root, amaro.LIVE_DTB.read_bytes(),
                         amaro.LIVE_DTB.with_name("iomem.txt").read_text(), plain, opts.profile,
                         read_only=opts.read_only, mac_battery=opts.mac_battery) as (_, boot):
                args, store, _, _ = boot
                if opts.read_only:
                    print("Read-only session. Progress, bookmarks and light changes will disappear on exit.",
                          file=sys.stderr, flush=True)
                subprocess.run([*args, "-display", "none" if opts.headless else amaro.COCOA,
                                "-serial", "stdio"], pass_fds=store.fds if store else (), check=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        if (isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EROFS)
                and not opts.read_only):
            parser.error("Storage unavailable. With a saved profile, retry with --read-only. "
                         "Temporary simulator space is still required.")
        parser.error(str(exc))


if __name__ == "__main__":
    main()
