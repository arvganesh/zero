"""Boot both ARM32 RAM readers with synthetic shelves, journals and device trees."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import amaro
from qemu import entry_audit, fault_trial, high_trial, ram_map, ram_shelf, retained
from qemu.test_irq_trial import compile_tree
from qemu.test_native_faults import DTS
from qemu.test_retained import HEADER, change, pack, volume


@unittest.skipUnless(sys.platform == "darwin", "Mac QEMU and native font atlas required")
class RetainedGuest(unittest.TestCase):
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

        def launch(stub, name, image):
            elf = cls.root / (name + ".elf")
            elf.write_bytes(image)
            return [
                amaro.QEMU, "-machine", "amaro32,memory-backend=memory", "-accel", "tcg",
                "-nodefaults", "-no-reboot", "-display", "none", "-nic", "none",
                "-serial", "stdio", "-kernel", stub, *ram_shelf._loader(elf),
                *ram_shelf._loader(tree, ram_map.DTB)]
        cls.args = {profile: launch(stub, profile, amaro.compile_micro(profile, atlas=atlas, offline=True))
                    for profile, stub in (("ram-shelf", low), ("high-ram", high))}
        # Exercise the actual guest error paths with a disposable diagnostic
        # reader. Keep the ordinary reader for the following recovery boots.
        with tempfile.TemporaryDirectory() as build:
            src = Path(build)
            fault_trial._stage(src)
            journal = src / "src/bin/room_journal.rs"
            before = "let before = read(id);"
            after = "let after = read(id);"
            fault_trial._replace(journal, before, """if next.generation == 3 && next.saved == 0 {
                store(id, 1, 0, [0; 4]);
                barrier();
            }
            """ + before)
            fault_trial._replace(journal, after, """if next.generation == 3 && next.saved == 1 {
                store(id, slot, 0, [0; 4]);
                barrier();
            }
            """ + after)
            diagnostic = fault_trial._compile(src, atlas, features="high-ram").read_bytes()
            cls.args["diagnostic"] = launch(high, "diagnostic", diagnostic)
        cls.shelf = retained.prepare(pack(volume(), volume(b"Two")))
        cls.one = retained.encode(cls.shelf, 0, 1, 1)
        cls.two = retained.encode(cls.shelf, 0, 2, 2)
        cls.initial = ["JOURNAL retained book=1 generation=1",
                       "JOURNAL retained book=1 generation=2"]

    def guest(self, lines, *, seed=b"", expected=None, shelf=None, keys=b"rnq", profile="high-ram"):
        # Seed a fresh sparse RAM file before launch and inspect it only after
        # exit. Compare the whole bank to catch edits to unrelated editions.
        if shelf is None:
            shelf = self.shelf
        if expected is None:
            expected = seed
        bank = retained.START - high_trial.RAM
        books = ram_map.SHELF_START - high_trial.RAM
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            ram = Path(tmp) / "ram"
            with ram.open("xb") as stream:
                stream.truncate(1 << 30)
                stream.seek(bank)
                stream.write(seed)
                stream.seek(books)
                stream.write(shelf)
            args = self.args[profile] + [
                "-object", "memory-backend-file,id=memory,size=1G,mem-path="
                + str(ram).replace(",", ",,") + ",share=on"]
            output = subprocess.run(args, capture_output=True, input=keys,
                                    timeout=15, check=True).stdout.decode("ascii")
            self.assertIn("PASS EL0 translation checks", output)
            self.assertIn("ROOM Read page=", output)
            self.assertTrue(output.endswith("DONE micro\n"), output)
            self.assertNotIn("ZEROJNL", output)
            self.assertEqual([s for s in output.splitlines() if s.startswith("JOURNAL ")], lines)
            with ram.open("rb") as stream:
                stream.seek(books)
                self.assertTrue(stream.read(len(shelf)) == shelf, "Changed immutable shelf")
                stream.seek(bank)
                actual = stream.read(retained.SIZE)
                self.assertTrue(actual == expected.ljust(retained.SIZE, b"\0"), "Unexpected bank")
        return output

    def test_prior_state_changed_before_write(self):
        damaged = self.one + bytes(4) + self.two[4:]
        output = self.guest(["JOURNAL recovered book=1 generation=2",
                             "JOURNAL unconfirmed book=1 reason=changed"],
                            profile="diagnostic", seed=self.one + self.two,
                            keys=b"rnpnl2rnq", expected=damaged)
        self.assertIn("ROOM Read page=3 ", output)
        self.assertIn("book=2", output)
        self.guest(["JOURNAL recovered book=1 generation=1", self.initial[1]],
                   seed=damaged, expected=self.one + self.two)

    def test_bad_readback_does_not_publish_a_confirmation(self):
        third = retained.encode(self.shelf, 0, 3, 2, marks=[retained.anchor(self.shelf, 0, 2)])
        damaged = bytes(4) + third[4:] + self.two
        output = self.guest(["JOURNAL recovered book=1 generation=2",
                             "JOURNAL unconfirmed book=1 reason=readback"],
                            profile="diagnostic", seed=self.one + self.two,
                            keys=b"rbnpl2rnq", expected=damaged)
        self.assertIn("ROOM Read page=3 size=1 dark=false marks=1 ", output)
        self.assertIn("book=2", output)
        self.guest(["JOURNAL recovered book=1 generation=2",
                    "JOURNAL retained book=1 generation=3"],
                   seed=damaged, keys=b"rbq", expected=third + self.two)

    def test_alternating_commits(self):
        self.guest(self.initial, expected=self.one + self.two)

    def test_duplicate_key_disables_both_editions(self):
        key = retained.encode(self.shelf, 1, 1, 1)[16:48]
        self.guest(["JOURNAL unavailable book=1", "JOURNAL unavailable book=2"],
                   shelf=change(self.shelf, HEADER + 4104, key), keys=b"rnl2rnq")

    def test_zero_key(self):
        self.guest(["JOURNAL unavailable book=1"], shelf=change(self.shelf, HEADER + 4104, bytes(32)))

    def test_embedded_pair_is_ambiguous(self):
        self.guest(["JOURNAL unavailable book=1"], shelf=change(self.shelf, HEADER + 4136, self.one))

    def test_foreign_edition(self):
        self.guest(["JOURNAL unavailable book=1"], seed=retained.encode(self.shelf, 1, 1, 1))

    def test_nonconsecutive_generations(self):
        self.guest(["JOURNAL unavailable book=1"], seed=self.one + retained.encode(self.shelf, 0, 4, 2))

    def test_exhausted_generation_is_read_only(self):
        newest = (1 << 64) - 1
        output = self.guest([f"JOURNAL recovered book=1 generation={newest}",
                             "JOURNAL unavailable book=1"],
                            seed=retained.encode(self.shelf, 0, newest, 2))
        self.assertIn("ROOM Home page=2 ", output)

    def test_torn_first_commit(self):
        self.guest(self.initial, seed=self.one[:64], expected=self.one + self.two)

    def test_torn_fourth_commit(self):
        three = retained.encode(self.shelf, 0, 3, 2, marks=[(2, 2, 2)])
        four = retained.encode(self.shelf, 0, 4, 3, marks=[(2, 2, 2)])
        torn = bytes(4) + four[4:64] + self.two[64:]
        output = self.guest(["JOURNAL recovered book=1 generation=3",
                             "JOURNAL retained book=1 generation=4"],
                            seed=three + torn, expected=three + four)
        self.assertIn("ROOM Read page=2 size=1 dark=false marks=1 ", output)

    def test_independent_second_edition(self):
        second = retained.encode(self.shelf, 1, 1, 1) + retained.encode(self.shelf, 1, 2, 2)
        self.guest(["JOURNAL recovered book=1 generation=2", "JOURNAL retained book=2 generation=1",
                    "JOURNAL retained book=2 generation=2"], keys=b"l2rnq",
                   seed=self.one + self.two, expected=self.one + self.two + second)

    def test_plain_reader_rejects_retained_marker(self):
        self.guest(["JOURNAL unavailable book=1", "JOURNAL unavailable book=2"],
                   profile="ram-shelf", seed=self.one + self.two)


if __name__ == "__main__":
    unittest.main()
