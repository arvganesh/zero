"""Check the linked ARM32 caller/probe memory contract, independently of execution."""
import hashlib

from .native_image import ARM_EXIDX, ELF, GNU_STACK, PERMISSIONS, PH, PT_LOAD, SH

BASES = (0x45800000, 0x47FE0000)


def _sections(data, offset, count, names, rows):
    sections = [SH.unpack_from(data, offset + i * SH.size) for i in range(count)]
    _, kind, flags, _, pos, length, *_ = sections[names]
    if (any(sections[0]) or kind != 3 or flags or not length or pos + length > offset
            or data[pos] or data[pos + length - 1]):
        raise ValueError("Malformed section name table or null section")
    strings = data[pos:pos + length]
    seen = {}
    end = ELF.size + len(rows) * PH.size
    for i, row in enumerate(sections[1:], 1):
        name_pos, kind, flags, addr, pos, size, link, info, align, stride = row
        stop = strings.find(b"\0", name_pos)
        name = strings[name_pos:stop]
        if (stop <= name_pos or name in seen or not size or not align or align & (align - 1)
                or addr % align or pos % align or pos < end or pos > offset or link >= count):
            raise ValueError("Malformed or overlapping ELF section")
        seen[name] = i
        end = pos + (0 if kind == 8 else size)
        if end > offset:
            raise ValueError("Truncated ELF section")
        if i <= 4:
            if info or stride or link != (1 if i == 2 else 0):
                raise ValueError("Unexpected allocated section metadata")
            continue

        # rustc can retain debug info from compiler-builtins. It must never
        # contribute to the address space or alias bytes in a load segment.
        if addr or flags not in (0, 0x30):
            raise ValueError("Unexpected allocated or writable metadata")
        if name == b".symtab":
            if kind != 2 or flags or stride != 16 or size % 16 or info > size // 16:
                raise ValueError("Malformed symbol table")
        elif name in (b".strtab", b".shstrtab"):
            if kind != 3 or flags or link or info or stride or data[pos] or data[end - 1]:
                raise ValueError("Malformed string table")
        elif name == b".ARM.attributes":
            if kind != 0x70000003 or flags or link or info or stride:
                raise ValueError("Malformed ARM attributes section")
        elif not (name.startswith(b".debug_") and kind == 1 and not link and not info):
            raise ValueError("Unexpected static ELF metadata")
    if (seen.get(b".shstrtab") != names or b".symtab" in seen
            and sections[seen[b".symtab"]][6] != seen.get(b".strtab")):
        raise ValueError("Wrong ELF string table link")

    # Exact section-to-segment correspondence prevents invisible writable
    # state or a second executable allocation, even with valid load headers.
    for index, name, kind, flags, segment in (
        (1, b".text", 1, (6,), rows[0]),
        (2, b".ARM.exidx", ARM_EXIDX, (0x82,), rows[4]),
        (3, b".rodata", 1, (2, 0x12, 0x32), rows[1]),
        (4, b".stack", 8, (3,), rows[2]),
    ):
        _, typ, attrs, addr, pos, size, _, _, align, _ = sections[index]
        start = segment[3]
        if index == 3:
            start += rows[4][5]
            start = (start + align - 1) & -align
        if (seen.get(name) != index or typ != kind or attrs not in flags
                or addr != start or pos - segment[1] != addr - segment[3]
                or addr + size != segment[3] + segment[5]):
            raise ValueError("Allocated section disagrees with the linked memory map")


def audit(data: bytes, base: int) -> dict:
    """Return JSON-safe layout evidence for either simulation address."""
    if type(base) is not int or base not in BASES:
        raise ValueError("Unexpected caller base")
    if not isinstance(data, (bytes, bytearray)) or not ELF.size <= len(data) <= 4 << 20:
        raise ValueError("Expected a bounded ARM32 ELF")
    data = bytes(data)
    (ident, kind, machine, version, entry, phoff, shoff, flags, ehsize,
     phsize, phnum, shsize, shnum, strings) = ELF.unpack_from(data)
    if (ident != b"\x7fELF\x01\x01\x01" + bytes(9) or kind != 2 or machine != 40
            or version != 1 or flags != 0x05000200 or entry != base):
        raise ValueError("Expected little-endian ARM EABI5 executable at the caller base")
    if (ehsize != ELF.size or phoff != ELF.size or phsize != PH.size or phnum != 5
            or phoff + phnum * phsize > shoff or shsize != SH.size or shoff % 4
            or not 4 < strings < shnum <= 64 or shoff + shnum * shsize != len(data)):
        raise ValueError("Malformed ELF header tables")
    rows = [PH.unpack_from(data, phoff + i * PH.size) for i in range(phnum)]
    if [row[0] for row in rows] != [PT_LOAD] * 3 + [GNU_STACK, ARM_EXIDX]:
        raise ValueError("Unexpected static program headers")

    stack, top = base + 0x18000, base + 0x1C000
    previous, file_end = base, phoff + phnum * phsize
    segments = []
    for row, mode in zip(rows, (5, 4, 6)):
        _, pos, va, pa, size, memory, permission, align = row
        if (va != pa or pa < previous or not memory or permission != mode
                or align != 4096 or (pa - pos) % align or pos < file_end or pos + size > shoff):
            raise ValueError("Invalid load permissions, alignment or bounds")
        if mode == 6:
            if size or pa != stack or pa + memory != top:
                raise ValueError("Expected only a 16 KiB zero-fill stack")
        elif size != memory or pa + memory > base + 0x14000 or (mode == 5 and (pa != base or size < 4)):
            raise ValueError("Invalid caller or constants extent")
        previous, file_end = pa + memory, pos + size
        segments.append(dict(start=pa, end=previous, offset=pos, file_size=size,
                             memory_size=memory, flags=PERMISSIONS[mode]))

    if rows[3][1:] != (0, 0, 0, 0, 0, 6, 0):
        raise ValueError("Unexpected GNU stack metadata")
    index = rows[4]
    if (index[1:4] != rows[1][1:4] or index[6:] != (4, 4) or index[4] != index[5]
            or index[4] % 8 or not 0 < index[4] < rows[1][4]):
        raise ValueError("Invalid ARM exception index")
    _sections(data, shoff, shnum, strings, rows)
    return dict(sha256=hashlib.sha256(data).hexdigest(), entry=entry, segments=segments,
                stack_start=stack, stack_end=top, hardware_ready=False)
