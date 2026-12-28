"""Exercise the dispatch packer entirely in memory with synthetic inputs."""
import copy
import struct
import unittest
import zlib

from . import dispatch_image as dispatch, native_image as elf, ram_map, ram_shelf, retained
from .test_irq_trial import compile_tree
from .test_native_faults import DTS
from .test_ram_map import IOMEM
from .test_retained import pack as plain_shelf, volume
from .test_slot_map import named, reserved


def _fixture():
    """Minimal ELF structure for the auditor. No runnable program or compiler."""
    ro = (elf.MARKER + b"\xcf" + elf.HIGH_MARKER + elf.MDP_MARKER + elf.RETURN_MARKER
          + elf.BOOT_WATCH_MARKER + elf.BOOT_WATCH_WORDS + elf.RETURN_CONFIRMATION
          + b"ROOM Library books=INKVIEW1PASS RAM shelf records=")
    names = b"\0.text\0.ARM.exidx\0.rodata\0.data\0.bss\0.shstrtab\0"
    raw = bytearray(0x5000 + 7 * elf.SH.size)
    elf.ELF.pack_into(raw, 0, b"\x7fELF\1\1\1", 2, 40, 1, 0x46008000, elf.ELF.size,
                      0x5000, 0x05000200, elf.ELF.size, elf.PH.size, 4, elf.SH.size, 7, 6)
    sections = [(b".text", 1, 6, 0x46008000, 0x1000, 4),
                (b".ARM.exidx", elf.ARM_EXIDX, 2, 0x46009000, 0x2000, 8),
                (b".rodata", 1, 2, 0x46009008, 0x2008, len(ro)),
                (b".data", 1, 3, 0x46200000, 0x3000, 4),
                (b".bss", 8, 3, 0x46201000, 0x4000, 8192),
                (b".shstrtab", 3, 0, 0, 0x4000, len(names))]
    for i, (name, kind, flags, address, offset, length) in enumerate(sections, 1):
        elf.SH.pack_into(raw, 0x5000 + i * elf.SH.size, names.index(name), kind, flags,
                         address, offset, length, 0, 0, 4, 0)
    for i, (section, flags) in enumerate(((0, 5), (1, 4), (3, 6), (4, 6))):
        address, offset, size = sections[section][3:]
        if section == 1:
            size += len(ro)
        elf.PH.pack_into(raw, elf.ELF.size + i * elf.PH.size, 1, offset, address, address,
                         0 if section == 4 else size, size, flags, 4096)
    raw[0x1000:0x1004] = b"CODE"
    raw[0x2008:0x2008 + len(ro)] = ro
    raw[0x3000:0x3004] = b"DATA"
    raw[0x4000:0x4000 + len(names)] = names
    return bytes(raw)


class Dispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = compile_tree(DTS)
        cls.image = _fixture()
        cls.shelf = plain_shelf(volume())

    def inputs(self, *, tree=None, iomem=IOMEM, shelf=None):
        tree = self.tree if tree is None else tree
        shelf = self.shelf if shelf is None else shelf
        layout = ram_map.validate(tree, self.image, len(shelf), iomem=iomem, high=True,
                                  bellatrix=True, stock_return=True, boot_watch=True)
        return layout, self.image, tree, iomem, shelf

    def test_payload_sizes_checksums_gaps_and_bss(self):
        inputs = self.inputs()
        raw = dispatch.pack(inputs)
        self.assertIs(type(raw), bytes)
        self.assertEqual((dispatch.LOADER, dispatch.BASE, dispatch.SIZE, len(raw)),
                         (0x45800000, 0x4C000000, 0x1400000, 0x1400000))
        kernel = bytearray(0x300000)
        for segment in inputs[0]["segments"]:
            start = segment["start"] - 0x46000000
            size, offset = segment["file_size"], segment["offset"]
            kernel[start:start + size] = self.image[offset:offset + size]
        header = struct.pack("<8I", 0x314D525A, 1, len(kernel), len(self.tree), len(self.shelf),
                             zlib.crc32(kernel), zlib.crc32(self.tree), zlib.crc32(self.shelf))
        self.assertTrue(raw[:0x80000] == header.ljust(0x80000, b"\0"))
        self.assertTrue(raw[0x80000:0x100000] == self.tree.ljust(0x80000, b"\0"))
        self.assertTrue(raw[0x100000:0x400000] == kernel)
        self.assertTrue(raw[0x400000:] == self.shelf.ljust(0x1000000, b"\0"))
        self.assertEqual(raw[0x108000:0x108004], b"CODE")
        self.assertEqual(raw[0x300000:0x300004], b"DATA")

    def test_maximum_shelf_ends_with_only_the_expected_padding(self):
        clips = ram_shelf.MAX_RECORDS - 1 - len(volume())
        shelf = plain_shelf(volume(clips=clips))
        raw = dispatch.pack(self.inputs(shelf=shelf))
        self.assertEqual(len(raw), 0x1400000)
        self.assertEqual(struct.unpack_from("<I", raw, 16)[0], len(shelf))
        self.assertTrue(raw[0x400000:-4096] == shelf)
        self.assertFalse(any(raw[-4096:]))
        shelf[-2] ^= 1
        self.assertNotEqual(raw[-4098], shelf[-2])

    def test_revalidate_source_and_loader_windows(self):
        for start, end in ((0x45800000, 0x45820000), (0x4C000000, 0x4D400000)):
            for addr, size in ((start, 1), (start - 1, 2), (end - 1, 1)):
                for kwargs in (dict(iomem=named(addr, size)), dict(tree=reserved(addr, size)),
                               dict(tree=reserved(addr, size, node=True))):
                    # Each is admissible for a direct reader. Only the
                    # dispatch profile needs to exclude these extra windows.
                    inputs = self.inputs(**kwargs)
                    with self.subTest(at=hex(addr)), self.assertRaises(ValueError) as error:
                        dispatch.pack(inputs)
                    self.assertNotIn("private-test", str(error.exception))
            self.assertEqual(len(dispatch.pack(self.inputs(tree=reserved(start - 1), iomem=named(end)))),
                             0x1400000)

    def test_reaudit_layout_profile_and_irq_routes(self):
        layout, image, tree, iomem, shelf = self.inputs()
        wrong = copy.deepcopy(layout)
        wrong["segments"][0]["start"] += 4
        for inputs in ((wrong, image, tree, iomem, shelf),
                       (layout, image.replace(elf.BOOT_WATCH_WORDS, bytes(16)), tree, iomem, shelf),
                       (layout, image, tree, None, shelf), (layout, image, tree, iomem, b""),
                       (layout, image[:-1], tree, iomem, shelf),
                       self.inputs(tree=compile_tree(DTS.replace("1 11 0xf08", "1 12 0xf08"))),
                       (), None):
            with self.assertRaises(ValueError):
                dispatch.pack(inputs)

    def test_reject_bad_transport_and_nonplain_shelves(self):
        damaged = self.shelf.copy()
        damaged[-2] ^= 1
        truncated = self.shelf.copy()
        truncated[-1] = 0
        struct.pack_into("<I", truncated, 16, zlib.crc32(truncated[4096:]))
        for shelf in (damaged, truncated, retained.prepare(self.shelf),
                      ram_shelf.pack([(0, b"invalid index")])):
            with self.assertRaises(ValueError):
                dispatch.pack(self.inputs(shelf=shelf))


if __name__ == "__main__":
    unittest.main()
