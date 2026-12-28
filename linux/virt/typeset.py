"""Lay out three bundled EPUBs as a grayscale, memory-resident shelf."""
from functools import lru_cache
from pathlib import Path
import math
import random
import re
import struct
import subprocess

from PIL import Image, ImageDraw, ImageFont

W, H = 1272, 1696
M = 80
BLACK = 16
OUT = Path("target/gpl-virt")
BOOKS = ["The-Crossing", "The-Night-Train", "Windfall"]


@lru_cache(None)
def font(size, style="body"):
    face, index = {
        "body": ("Baskerville", 0), "title": ("Baskerville", 4),
        "italic": ("Baskerville", 2), "sans": ("Avenir Next", 5),
        "bold": ("Avenir Next", 2),
    }[style]
    return ImageFont.truetype("/System/Library/Fonts/" +
                              ("Supplemental/" if face == "Baskerville" else "") +
                              face + ".ttc", size, index=index)


def label(d, x, y, text, size=30, face="bold", anchor="ls", ink=BLACK):
    d.text((x, y), text, font=font(size, face), anchor=anchor, fill=ink)


def engraving():
    # Cut a lighthouse silhouette into a field of horizontal ink strokes.
    w, h = W - 2*M, 498
    art = Image.new("L", (w, h), 245)
    d = ImageDraw.Draw(art)
    rand = random.Random(29)
    for y in range(0, 310, 5):
        d.line((0, y, w, y), 104 + y//3, 1)
    d.ellipse((205, 66, 505, 366), 255)
    for x, y, r in [(563, 106, 24), (621, 81, 16), (127, 171, 19), (602, 155, 12)]:
        d.line([(x-r, y-6), (x-r//3, y-4), (x, y), (x+r//3, y-7), (x+r, y-10)], 0, 4)
    for i in range(3):
        pts = [(x, 278 + 12*i + 19*math.sin(x/92+i*2) +
                6*math.cos(x/31+i) + rand.randint(-3, 3)) for x in range(0, w+12, 8)]
        d.polygon(pts+[(w, h), (0, h)], 175-52*i)
    d.rectangle((0, 312, w, h), 240)
    for y in range(313, h, 4):
        for x in range(-80, w, 54):
            shade = 182 if abs(x-320) < rand.randrange(20, 155) else rand.randrange(15, 115)
            d.line((x+rand.randrange(18), y, x+rand.randrange(45, 98), y-1), shade, 2)
    d.polygon([(880, 240), (737, 243), (673, 280), (591, 296), (556, 351),
               (440, 372), (403, 420), (281, 452), (210, h), (w, h), (w, 172)], BLACK)
    for i in range(1600):
        x, y = rand.randrange(270, w), rand.randrange(227, h)
        if art.getpixel((x, y)) == BLACK:
            d.line((x, y, x-rand.randrange(2, 23), y+rand.randrange(2, 11)), rand.randrange(45, 170), 1)
    d.polygon([(772, 245), (787, 103), (833, 103), (849, 245)], 255, outline=0, width=5)
    d.polygon([(821, 105), (834, 105), (849, 245), (821, 245)], 30)
    for y in [135, 180, 222]:
        d.rectangle((800, y, 806, y+12), BLACK)
    d.rectangle((774, 99, 844, 110), 0)
    d.rectangle((788, 70, 831, 99), 0)
    for x in range(793, 828, 10):
        d.rectangle((x, 76, x+6, 94), 255)
    d.polygon([(780, 71), (810, 50), (840, 71)], 0)
    d.line((810, 41, 810, 59), 0, 4)
    d.rectangle((852, 208, 942, 245), 255, outline=0, width=4)
    d.polygon([(843, 211), (864, 188), (926, 188), (951, 211)], 0)
    for x in (866, 889, 912):
        d.rectangle((x, 220, x+9, 243), 0)
    d.line((96, 353, 173, 353), 0, 6)
    d.polygon([(135, 290), (135, 346), (99, 346)], 0)
    d.polygon([(140, 298), (140, 346), (167, 346)], 255, outline=0, width=2)
    return art


def cover(index):
    art = Image.new("L", (166, 200), BLACK if index == 1 else 232)
    d = ImageDraw.Draw(art)
    if index == 1:
        d.ellipse((74, 18, 142, 86), 255)
        for x in range(4, 166, 13):
            d.polygon([(x-16, 136), (x, 75+x % 31), (x+16, 136)], 100)
        d.rectangle((0, 127, 166, 200), 0)
        for x in (6, 22, 38, 54, 70, 86, 102, 118):
            d.rectangle((x, 134, x+9, 144), 255)
        for x in range(8, 166, 18):
            d.line((x, 199, 80+x//4, 160), 210, 2)
    else:
        for x in range(0, 166, 6):
            d.line((x, 0, x, 200), 180)
        d.line((79, 98, 92, 44, 115, 15), 0, 7)
        d.polygon([(89, 51), (53, 48), (22, 16), (62, 19)], 20)
        d.line((34, 23, 81, 45), 245, 2)
        d.ellipse((55, 60, 112, 137), 0)
        d.ellipse((28, 99, 138, 186), 0)
        d.arc((41, 104, 117, 178), 110, 167, 255, 4)
    return art


def home(books):
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.ellipse((M, 60, M+54, 114), BLACK)
    d.ellipse((M+14, 74, M+40, 100), 255)
    label(d, 153, 106, "Zero", 51, "title")
    label(d, W-M, 102, "0 3    /    B O O K S", 24, "bold", "rs")
    d.line((M, 151, W-M, 151), BLACK, 3)
    label(d, M, 292, "Library", 134, "body")
    im.paste(engraving(), (M, 358))
    label(d, M, 967, books[0][0], 90, "title")
    label(d, M, 1035, "InkLab    /    Short fiction", 35, "sans")
    for i, (title, _, _) in enumerate(books):
        y = 1100+265*(i-1)
        if i:
            d.line((M, y, W-M, y), 95, 2)
            im.paste(cover(i), (M, y+32))
            label(d, 293, y+125, title, 68, "title")
            label(d, 293, y+186, "InkLab    /    Short fiction", 32, "sans")
        cx, cy = W-M-58, y+132 if i else 962
        if not i:
            d.ellipse((cx-58, cy-58, cx+58, cy+58), BLACK)
        ink = BLACK if i else 255
        d.line((cx-26, cy, cx+24, cy), ink, 5)
        d.line([(cx+5, cy-21), (cx+26, cy), (cx+5, cy+21)], ink, 5)
    d.line((M, 1630, W-M, 1630), BLACK, 3)
    return im


def extract(slug):
    raw = subprocess.check_output(["target/stock-arm32/release/reader",
                                   f"samples/{slug}.epub", "--room-text"])
    fields = []
    while raw:
        n, = struct.unpack_from("<I", raw)
        fields.append(raw[4:4+n].decode())
        raw = raw[4+n:]
    return fields[0], fields[1], fields[2:]


def layout(chapters):
    pages = []
    f = font(41)
    for chapter in chapters:
        heading, body = chapter.split("\n", 1)
        lines = []
        y = 300
        for paragraph in body.strip().split("\n\n"):
            row = ""
            for word in paragraph.split()+[None]:
                if word and f.getlength((row+" "+word).strip()) <= W-2*M:
                    row = (row+" "+word).strip()
                    continue
                if y > 1530:
                    pages.append((heading, lines))
                    heading, lines, y = "", [], 206
                lines.append((y, row))
                row = word
                y += 55
            y += 18
        pages.append((heading, lines))
    return pages


def page(title, item, number, count):
    heading, lines = item
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    d.line([(M+15, 67), (M, 82), (M+15, 97)], BLACK, 4)
    label(d, M+41, 94, "Library", 32)
    label(d, W-M, 95, title, 37, "italic", "rs")
    d.line((M, 133, W-M, 133), BLACK, 2)
    if heading:
        size = 72
        while font(size, "title").getlength(heading) > W-2*M:
            size -= 2
        label(d, M, 227, heading, size, "title")
    for y, text in lines:
        label(d, M, y, text, 41, "body")
    d.rectangle((M, 1590, W-M, 1593), 201)
    d.rectangle((M, 1589, M+round((W-2*M)*number/count), 1595), BLACK)
    label(d, M, 1650, f"{number}   /   {count}", 29)
    label(d, W-M, 1650, f"{round(100*number/count)}%", 29, "sans", "rs")
    return im


def pack():
    # Store horizontal ink spans as XRGB. Large white runs cost no payload.
    # Each frame starts with its byte length, followed by (offset, size, pixels).
    with (OUT/"shelf.gray").open("rb") as src, (OUT/"shelf.bin").open("wb") as out:
        out.write(src.read(3))
        while data := src.read(W*H):
            pixels = Image.frombytes("L", (W, H), data).convert("RGBA").tobytes()
            buf = bytearray()
            start = 0
            for blank in re.finditer(b"\xff{48,}", data+b"\xff"*48):
                end = blank.start()*4
                if end > start:
                    buf.extend(struct.pack("<II", start, end-start))
                    buf.extend(pixels[start:end])
                start = blank.end()*4
            out.write(struct.pack("<I", len(buf)))
            out.write(buf)


if __name__ == "__main__":
    books = [extract(s) for s in BOOKS]
    first = home(books)
    first.save(OUT/"library.png")
    with (OUT/"shelf.gray").open("wb") as out:
        layouts = [layout(b[2]) for b in books]
        out.write(bytes(len(p) for p in layouts))
        out.write(first.tobytes())
        for book, items in zip(books, layouts):
            print(book[0], len(items))
            for n, item in enumerate(items, 1):
                frame = page(book[0], item, n, len(items))
                if n == 1:
                    frame.save(OUT/(book[0]+".png"))
                out.write(frame.tobytes())
    pack()
