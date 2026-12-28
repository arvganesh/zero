"""Create an ephemeral native shelf in QEMU RAM, without an eMMC image."""
import struct
import zlib

from .book_image import PAGE

HEADER = 4096
MAGIC = b"ZERORAM1"
CAPACITY = 16 << 20
MAX_RECORDS = (CAPACITY - HEADER) // PAGE
TRANSLATED = "amaro-hwtcon.translated-dma=on"


def pack(records):
    """Serialize the native reader's fixed-size records, including their terminators."""
    if not 1 <= len(records) <= MAX_RECORDS:
        raise ValueError(f"RAM shelf needs 1 to {MAX_RECORDS} records. Try a smaller selection.")
    size = len(records) * PAGE
    data = bytearray(HEADER + size)
    for i, (_, contents) in enumerate(records):
        if len(contents) >= PAGE:
            raise ValueError(f"Oversize RAM shelf record {i}")
        start = HEADER + i * PAGE
        data[start:start + PAGE] = contents.ljust(PAGE - 1, b" ") + b"\x0c"
    crc = zlib.crc32(memoryview(data)[HEADER:])
    struct.pack_into("<8sIII", data, 0, MAGIC, len(records), size, crc)
    return data


def _loader(path, address=None):
    name = str(path).replace(",", ",,")
    raw = "" if address is None else f",addr={address:#x},force-raw=on"
    return ["-device", f"loader,file={name}{raw}"]


def attach(folder, args, dtb, elf, records):
    """Validate the layout before creating or supplying any shelf to the guest."""
    from . import irq_map, ram_map
    if "-kernel" not in args or any(opt in args for opt in ("-drive", "-bios", "-blockdev")):
        raise ValueError("Expected a direct QEMU launch without block storage")
    if args[-4:] != _loader(elf) + _loader(dtb, ram_map.DTB):
        raise ValueError("Unexpected direct loader arguments")
    payload = pack(records)
    tree, image = dtb.read_bytes(), elf.read_bytes()
    selectors = [arg for arg in args if isinstance(arg, str) and arg.startswith("amaro-hwtcon.translated-dma=")]
    if selectors and (selectors != [TRANSLATED] or args[args.index(TRANSLATED)-1] != "-global"):
        raise ValueError("Ambiguous simulator DMA profile")
    ram_map.validate(tree, image, len(payload), translated=bool(selectors))
    irq_map.validate(tree)
    # Load the exact bytes validated here, even if the next Cargo build
    # replaces the shared output before QEMU opens the guest files.
    def snapshot(name, contents):
        path = folder.absolute() / name
        with path.open("xb") as stream:
            stream.write(contents)
        path.chmod(0o400)
        return path

    return (args[:-4] + _loader(snapshot("reader.elf", image))
            + _loader(snapshot("tree.dtb", tree), ram_map.DTB)
            + _loader(snapshot("shelf.bin", payload), ram_map.SHELF_START))
