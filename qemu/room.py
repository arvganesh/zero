"""Prepare a temporary AO5 book with three proportional layouts and KOReader excerpts."""
from bisect import bisect_right
import json
import zlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import unicodedata


SIZES = (32, 37, 44)
LEADING = (46, 53, 63)
PUNCT = "‘’“”–—…•"


def code(ch):
    if ch in PUNCT:
        return 128 + PUNCT.index(ch)
    return ord(ch) if 32 <= ord(ch) <= 255 else 63


def fonts(out):
    """Use FreeType on the Mac. Only the resulting local build needs the atlas."""
    out.mkdir(exist_ok=True, parents=True)
    binary = out / "room-font"
    src = Path("qemu/room_font.c")
    flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "freetype2"], text=True)
    subprocess.run(["cc", "-O2", str(src), "-o", binary, *flags.split()], check=True)
    root = Path("/System/Library/Fonts/Supplemental")
    regular = os.getenv("INKLAB_SERIF", str(root / "Georgia.ttf"))
    bold = os.getenv("INKLAB_SERIF_BOLD", str(root / "Georgia Bold.ttf"))
    sans = os.getenv("INKLAB_SANS", str(root / "Arial.ttf"))
    heavy = os.getenv("INKLAB_SANS_BOLD", str(root / "Arial Bold.ttf"))
    faces = [(heavy, 26), (sans, 32), (heavy, 34), *((regular, n) for n in SIZES),
             (regular, 57), (regular, 86), (bold, 46)]
    args = [item for face, size in faces for item in (face, str(size))]
    if any(not Path(face).is_file() for face, _ in faces):
        raise ValueError("Set INKLAB_SERIF, INKLAB_SERIF_BOLD, INKLAB_SANS and INKLAB_SANS_BOLD to local TTF files")
    data = subprocess.check_output([binary, *args])
    offsets = bytearray()
    index = 0
    widths = []
    for _ in faces:
        advances = []
        for ch in range(256):
            offsets += struct.pack("<I", index + len(faces)*256*4)
            advance, _, _, w, h = data[index:index+5]
            index += 5 + (w*h+1)//2
            advances.append(advance)
        widths.append(advances)
    if index != len(data):
        raise ValueError("Invalid local font atlas")
    atlas = out / "room.atlas"
    # include_bytes! tracks mtime. Preserve Cargo's warm build across launches.
    image = offsets + data
    if not atlas.is_file() or atlas.read_bytes() != image:
        atlas.write_bytes(image)
    return atlas.resolve(), widths


def cover_tool(out):
    binary = out / "room-cover"
    subprocess.run(["cc", "-O2", "qemu/room_cover.c", "-framework", "ImageIO",
                    "-framework", "CoreFoundation", "-framework", "CoreGraphics",
                    "-o", binary], check=True)
    return binary


def publication(epub):
    raw = subprocess.check_output(["cargo", "run", "--quiet", "--locked", "--release", "-p",
                                   "reader", "--features", "inklab/amaro", "--", epub, "--room-text", "--cover"])
    length, = struct.unpack_from("<I", raw)
    pos, fields = length + 4, []
    cover = raw[4:pos]
    while pos < len(raw):
        length, = struct.unpack_from("<I", raw, pos)
        pos += 4
        fields.append(unicodedata.normalize("NFC", raw[pos:pos+length].decode()))
        pos += length
    title, author, *chapters = fields
    # Keep bundled EPUB bytes unchanged so existing edition IDs still match.
    if author.strip() == "InkLab" and epub.resolve().parent == Path("samples").resolve():
        author = "Zero"
    return title.strip() or epub.stem, author.strip(), chapters, cover


def clean(text):
    return " ".join(text.split())


def library_metadata(title, author):
    """Keep the display labels intact and add keys for the ASCII touch keyboard."""
    def key(text):
        folded = unicodedata.normalize("NFKD", text.casefold()).replace("’", "'")
        folded = "".join(c for c in folded if not unicodedata.combining(c))
        folded = re.sub("[^a-z0-9]+", " ", folded.replace("'", ""))
        return folded.strip().encode("ascii")[:250] + b"\0"

    labels = (clean(title)[:200], clean(author)[:160])
    display = b"".join(s.encode() + b"\0" for s in labels)
    # Two original labels fit before byte 1536, two keys before the
    # native position at byte 2048. Neither affects the edition digest.
    return display.ljust(1536 - 18, b"\0") + b"ZEROFIND" + b"".join(map(key, labels))


def highlights(path, title, text):
    if not path:
        return []
    if not path.is_file() or path.stat().st_size > 8*1024*1024:
        raise ValueError("Expected a KOReader JSON export up to 8 MiB")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("Expected a KOReader JSON object")
    docs = payload.get("documents", [payload])
    if not isinstance(docs, list):
        raise ValueError("Invalid documents list")
    matches = [doc for doc in docs if isinstance(doc, dict) and
               isinstance(doc.get("title"), str) and clean(doc["title"]).casefold() == clean(title).casefold()]
    if len(matches) != 1 or not isinstance(matches[0].get("entries"), list):
        raise ValueError("Expected one KOReader document with matching EPUB title and an entries list")
    entries = matches[0]["entries"]
    if len(entries) > 512:
        raise ValueError("The current notebook accepts up to 512 entries")
    result = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str):
            continue
        quote = clean(unicodedata.normalize("NFC", entry["text"]))
        start = text.find(quote)
        if not quote or start < 0 or text.find(quote, start+1) >= 0:
            continue
        note = entry.get("note")
        result.append((start, quote, clean(note) if isinstance(note, str) else ""))
    print(f"KOReader matched {len(result)}/{len(entries)} unique excerpts by text. "
          "Unmatched or ambiguous entries were skipped.", file=sys.stderr)
    return sorted(result)


def layout(chapters, widths, size):
    """Positions are Unicode offsets in whitespace-normalized source text."""
    pages, starts = [], []
    origin = 0
    for num, (heading, body, skipped) in enumerate(chapters):
        starts.append(len(pages))
        lines = []
        start = origin
        cursor = origin + skipped
        space = widths[32]
        leading = LEADING[size]
        used = 0
        limit = 1190
        for para in body.split("\n\n"):
            if not para:
                continue
            line, width = "", 0
            for word in para.split():
                token_width = sum(widths[code(c)] for c in word)
                if line and width + space + token_width > 1080:
                    lines.append((line, cursor - len(line) - 1))
                    line, width = "", 0
                if line:
                    line += " "
                    width += space
                for j, ch in enumerate(word):
                    w = widths[code(ch)]
                    if width+w > 1080:
                        lines.append((line, cursor+j-len(line)))
                        line, width = "", 0
                    line += ch
                    width += w
                cursor += len(word) + 1
            if line:
                lines.append((line, cursor - len(line) - 1))
                lines.append(("", cursor))
        page = []
        for line, anchor in lines:
            if not line and not page:
                continue
            step = leading if line else leading//3
            if line and used + step > limit:
                pages.append((start, num, "\n".join(page).rstrip()))
                start, page, used, limit = anchor, [], 0, 1370
            page.append(line)
            used += step
        pages.append((start, num, "\n".join(page).rstrip()))
        origin += skipped + len(clean(body)) + 1
    return pages, starts


def prepare(epub, metrics, tool, notes=None):
    title, author, raw, cover = publication(epub)
    if len(raw) > 1024:
        raise ValueError("This edition supports up to 1024 spine items")
    chapters = []
    for i, text in enumerate(raw, 1):
        first, _, later = text.partition("\n\n")
        if later and len(first) <= 80:
            chapters.append((first, later, len(first)+1))
        else:
            chapters.append((f"Section {i}", text, 0))
    clips = highlights(notes, title, clean(" ".join(raw)))
    variants = [layout(chapters, metrics[3+i], i) for i in range(3)]
    positions = [[pos for pos, _, _ in pages] for pages, _ in variants]
    counts = [len(p) for p in positions]
    if 1 + len(chapters) + len(clips) + sum(counts) > 16384:
        raise ValueError("Book too large for the three reading layouts")

    def anchor(pos):
        return [bisect_right(index, pos) for index in positions]

    def entry(numbers, text, extra=""):
        return 0, struct.pack("<4H", *numbers) + text.encode() + b"\0" + extra.encode() + b"\0"

    header = b"INKROOM1" + struct.pack("<5H", len(chapters), len(clips), *counts)
    records = [(0, header + library_metadata(title, author))]
    for i, (heading, _, _) in enumerate(chapters):
        records.append(entry([starts[i]+1 for _, starts in variants]+[i], heading))
    for pos, quote, note in clips:
        records.append(entry(anchor(pos)+[0], quote[:800], note[:800]))
    for pages, _ in variants:
        for pos, chapter, body in pages:
            records.append(entry(anchor(pos)+[chapter], body))
    # Eight 48-row strips per 288 x 384 grayscale cover.
    styles = {"The Crossing": 27, "The Night Train": 127, "Windfall": 203}
    seed = styles.get(title, zlib.crc32(title.encode()))
    pixels = subprocess.check_output([tool, str(seed)], input=cover)
    if len(pixels) != 55296:
        raise ValueError("Invalid jacket size")
    records.extend((0, pixels[i:i+6912]) for i in range(0, len(pixels), 6912))
    return records


def shelf(books, metrics, out, notes=None, *, state=None):
    """Card record 1 lists zero-based boundaries for contiguous book records."""
    if not 1 <= len(books) <= 32:
        raise ValueError("Select 1 to 32 EPUBs")
    records = []
    boundaries = [1]
    tool = cover_tool(out)
    titles = []
    for index, path in enumerate(books):
        volume = prepare(path, metrics, tool, notes if index == 0 else None)
        if state:
            state.attach_book(path, volume)
        titles.append(volume[0][1][18:].split(b"\0",1)[0].decode().casefold())
        records.extend(volume)
        if len(records) >= 16384:
            raise ValueError("Combined library exceeds 16384 card records")
        boundaries.append(1 + len(records))
    header = b"INKSHLF2" + struct.pack(f"<{len(books)+2}H", len(books), *boundaries)
    header += bytes(sorted(range(len(books)), key=titles.__getitem__))
    if state:
        header = state.attach_shelf(header)
    return [(0, header), *records]
