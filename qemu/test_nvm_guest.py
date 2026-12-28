"""Guest checks for the simulator's private sector journal, using synthetic shelves."""
from contextlib import nullcontext
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import cold_store, entry_audit, fault_trial, high_trial, ram_map, ram_shelf, retained
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_retained import HEADER, INDEX, change, pack, volume


@unittest.skipUnless(sys.platform == "darwin" and shutil.which(amaro.QEMU),
                     "macOS reader and amaro32 simulator required")
class NvmGuest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        atlas, _ = amaro.room.fonts(cls.root)
        tree = cls.root / "synthetic.dtb"
        tree.write_bytes(compile_tree(DTS))
        low = cls.root / "low-stub"
        entry_audit.compile_arm("qemu/entry32.rs", low, "qemu/entry32.ld", "aarch64-unknown-none")
        high = high_trial._stub(cls.root)

        def launch(stub, profile, image):
            elf = cls.root / (profile + ".elf")
            elf.write_bytes(image)
            return [
                amaro.QEMU, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-no-reboot", "-display", "none", "-nic", "none",
                "-serial", "stdio", "-kernel", stub, *ram_shelf._loader(elf),
                *ram_shelf._loader(tree, ram_map.DTB)]

        cls.args = {profile: launch(stub, profile, amaro.compile_micro(profile, atlas=atlas, offline=True))
                    for profile, stub in (("sim-journal", high), ("high-ram", high), ("ram-shelf", low))}
        # A temporary reader can see a single bad byte in one of its reads.
        # The underlying medium must remain inspectable after this error.
        with tempfile.TemporaryDirectory() as build:
            src = Path(build)
            fault_trial._stage(src)
            journal = src / "src/bin/room_nvm.rs"
            fault_trial._replace(journal, "let before = load(id, index)?;", """
                let mut before = load(id, index)?;
                if next.generation == 3 && next.page == 3 {
                    before[1 - slot][0] ^= 1;
                }""")
            fault_trial._replace(journal, 'let after = load(id, index).map_err(|_| "readback")?;', """
                let mut after = load(id, index).map_err(|_| "readback")?;
                if next.generation == 3 {
                    let fault = if next.page == 1 { 1 - slot } else { slot };
                    after[fault][0] ^= 1;
                }""")
            diagnostic = fault_trial._compile(src, atlas, features="sim-journal").read_bytes()
            cls.args["diagnostic"] = launch(high, "diagnostic", diagnostic)
        cls.plain = pack(volume(), volume(b"Two"))
        cls.shelf, _ = cold_store.prepare(cls.plain)
        cls.original = cold_store.as_retained(cls.shelf)
        cls.one = retained.encode(cls.original, 0, 1, 1)
        cls.two = retained.encode(cls.original, 0, 2, 2)
        cls.initial = ["JOURNAL durable book=1 generation=1", "JOURNAL durable book=1 generation=2"]
        cls.unavailable = ["JOURNAL unavailable book=1", "JOURNAL unavailable book=2"]

    def guest(self, lines, *, profile="sim-journal", keys=b"rnq", seed=b"", expected=None,
              attached=True, books=None, owner=None, ram_after=b""):
        # The store belongs to the original shelf. Some tests deliberately
        # send a different index or a malformed book to the guest.
        if owner is None:
            owner = self.shelf
        if books is None:
            books = owner
        if expected is None:
            expected = seed
        bank = retained.START - high_trial.RAM
        shelf = ram_map.SHELF_START - high_trial.RAM
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            ram = folder / "memory"
            with ram.open("xb") as stream:
                stream.truncate(1 << 30)
                stream.seek(shelf)
                stream.write(books)
            args = self.args[profile] + [
                "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                + str(ram).replace(",", ",,") + ",share=on"]
            session = cold_store.open_store(folder / "profile", owner) if attached else nullcontext()
            with session as store:
                if store:
                    # Simulate damaged media after host admission. Never
                    # touch the file during guest execution.
                    header = os.pread(store.fd, cold_store.HEADER, 0)
                    if seed:
                        self.assertEqual(os.pwrite(store.fd, seed, cold_store.HEADER), len(seed))
                    args.extend(store.qemu_args())
                proc = subprocess.run(args, input=keys, timeout=15, capture_output=True,
                                      pass_fds=store.fds if store else ())
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
                output = proc.stdout.decode("ascii")
                self.assertTrue(output.endswith("DONE micro\n"), output)
                self.assertIn("PASS EL0 translation checks", output)
                self.assertIn("ROOM Read page=", output)
                self.assertNotIn("ZEROJNL", output)
                self.assertEqual([s for s in output.splitlines() if s.startswith("JOURNAL ")], lines)
                with ram.open("rb") as stream:
                    stream.seek(bank)
                    self.assertTrue(stream.read(retained.SIZE) == ram_after.ljust(retained.SIZE, b"\0"),
                                    "Unexpected warm-reset bank contents")
                    stream.seek(shelf)
                    self.assertTrue(stream.read(len(books)) == books, "Changed immutable shelf")
                if store:
                    actual = os.pread(store.fd, cold_store.SIZE + 1, 0)
                    self.assertTrue(actual == header + expected.ljust(retained.SIZE, b"\0"),
                                    "Unexpected journal sector or header change")
        return output

    def test_unsupported_reader_builds(self):
        for profile in ("high-ram", "ram-shelf"):
            with self.subTest(profile=profile):
                self.guest(self.unavailable, profile=profile)

    def test_missing_drive(self):
        self.guest(self.unavailable, attached=False)

    def test_mismatched_identity_and_zero_identity(self):
        for identity in (bytes(32), bytes(range(32))):
            with self.subTest(identity=identity):
                self.guest(self.unavailable, books=change(self.shelf, INDEX + 144, identity))

    def test_other_save_modes_leave_device_untouched(self):
        self.guest([], books=self.plain)
        self.guest([s.replace("durable", "retained") for s in self.initial],
                   books=self.original, ram_after=self.one + self.two)

    def test_duplicate_key_disables_both_editions(self):
        key = retained.encode(self.original, 1, 1, 1)[16:48]
        self.guest(self.unavailable, books=change(self.shelf, HEADER + 4104, key), keys=b"rnl2rnq")

    def test_empty_key_and_embedded_copy_are_rejected(self):
        for offset, data in ((4104, bytes(32)), (4136, self.one)):
            with self.subTest(offset=offset):
                self.guest(self.unavailable[:1], books=change(self.shelf, HEADER + offset, data))

    def test_foreign_record_and_nonconsecutive_pair(self):
        # Both the guest and the host's final inspection must independently
        # reject media changed after admission. Never adopt or replace it.
        foreign = retained.encode(self.original, 1, 1, 1)
        jumped = self.one + retained.encode(self.original, 0, 4, 2)
        for seed, reason in ((foreign, "No recoverable"), (jumped, "Nonconsecutive")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.guest(self.unavailable[:1], seed=seed)

    def test_torn_first_write_can_retry(self):
        self.guest(self.initial, seed=self.one[:64], expected=self.one + self.two)

    def test_bad_checksum_preserves_survivor(self):
        bad = self.two[:-1] + bytes([self.two[-1] ^ 1])
        self.guest(["JOURNAL recovered book=1 generation=1", self.initial[1]],
                   seed=self.one + bad, expected=self.one + self.two)

    def test_changed_state_prevents_write(self):
        output = self.guest(["JOURNAL recovered book=1 generation=2",
                             "JOURNAL unconfirmed book=1 reason=changed"],
                            profile="diagnostic", seed=self.one + self.two, keys=b"rnpnl2rnq")
        self.assertIn("ROOM Read page=3 ", output)
        self.assertIn("book=2", output)

    def test_bad_readback_of_either_sector_stops_all_saves(self):
        # A successful write with bad readback must produce no durable
        # confirmation, even if just the untouched survivor appears damaged.
        marks = [retained.anchor(self.original, 0, 2)]
        for key, page, saved in ((b"p", 1, []), (b"b", 2, marks)):
            with self.subTest(page=page):
                third = retained.encode(self.original, 0, 3, page, marks=saved)
                output = self.guest(["JOURNAL recovered book=1 generation=2",
                                     "JOURNAL unconfirmed book=1 reason=readback"],
                                    profile="diagnostic", seed=self.one + self.two,
                                    expected=third + self.two, keys=b"r" + key + b"nl2rnq")
                self.assertIn("book=2", output)
                self.guest(["JOURNAL recovered book=1 generation=3"], seed=third + self.two,
                           keys=b"rq")

    def test_max_generation_remains_read_only(self):
        newest = (1 << 64) - 1
        seed = retained.encode(self.original, 0, newest, 2)
        output = self.guest([f"JOURNAL recovered book=1 generation={newest}", self.unavailable[0]],
                            seed=seed)
        self.assertIn("ROOM Home page=2 ", output)
        self.assertIn("ROOM Read page=3 ", output)

    def test_recovery_of_preferences_and_bookmarks(self):
        marks = [retained.anchor(self.original, 0, 3, size=2)]
        seed = retained.encode(self.original, 0, 1, 3, size=2, dark=True, marks=marks)
        after = retained.encode(self.original, 0, 2, 4, size=2, dark=True, marks=marks)
        output = self.guest(["JOURNAL recovered book=1 generation=1", self.initial[1]],
                            seed=seed, expected=seed + after)
        self.assertIn("ROOM Read page=3 size=2 dark=true marks=1 ", output)
        self.assertIn("ROOM Read page=4 size=2 dark=true marks=1 ", output)

    def test_other_edition_is_unchanged(self):
        second = retained.encode(self.original, 1, 1, 1) + retained.encode(self.original, 1, 2, 2)
        self.guest(["JOURNAL recovered book=1 generation=2", "JOURNAL durable book=2 generation=1",
                    "JOURNAL durable book=2 generation=2"], seed=self.one + self.two,
                   expected=self.one + self.two + second, keys=b"l2rnq")

    def test_last_edition_and_final_sector(self):
        owner, _ = cold_store.prepare(pack(*(volume(str(i).encode()) for i in range(32))))
        original = cold_store.as_retained(owner)
        last = retained.encode(original, 31, 1, 1) + retained.encode(original, 31, 2, 2)
        self.guest(["JOURNAL durable book=32 generation=1", "JOURNAL durable book=32 generation=2"],
                   owner=owner, expected=bytes(31 * 1024) + last, keys=b"l" + 7 * b"n" + b"4rnq")


if __name__ == "__main__":
    unittest.main()
