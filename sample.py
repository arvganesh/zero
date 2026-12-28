"""Build the original Zero sample stories as local, reproducible EPUBs."""
from html import escape
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED

root = Path(__file__).resolve().parent
out = root / 'samples'
out.mkdir(exist_ok=True)
chapters = re.findall(r"\[\s*'([^']+)',\s*`([^`]+)`", (root/'web/book.js').read_text())
assert len(chapters)==8 and chapters[0][0]=='The Crossing'
(out/'The-Crossing.txt').write_text('\n\n\n'.join(
    f'{i:02d}  {title}\n\n{text}' for i,(title,text) in enumerate(chapters,1))+'\n',encoding='utf-8')

def page(title,body):
    return f'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en" xml:lang="en">
<head><title>{escape(title)}</title></head><body>{body}</body></html>'''

def write_epub(slug, book_title, identifier, chapters):
    with ZipFile(out / (slug + '.epub'), 'w') as z:
        def add(name,content,kind=ZIP_DEFLATED):
            info=ZipInfo(name,(2026,1,1,0,0,0))
            info.external_attr=0o100644<<16
            z.writestr(info,content.encode('utf-8'),compress_type=kind)
        add('mimetype','application/epub+zip', ZIP_STORED)
        add('META-INF/container.xml','''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''')
        links,items,spine=[],[],[]
        for i,(title,text) in enumerate(chapters,1):
            path=f'chapter-{i}.xhtml'
            links.append(f'<li><a href="{path}">{escape(title)}</a></li>')
            items.append(f'<item id="c{i}" href="{path}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            paragraphs=''.join('<p>'+escape(p)+'</p>' for p in text.split('\n\n'))
            add(path,page(title,f'<h1>{escape(title)}</h1>{paragraphs}'))
        add('toc.xhtml',page('Contents','<nav epub:type="toc"><h1>Contents</h1><ol>'+''.join(links)+'</ol></nav>'))
        add('book.opf',f'''<?xml version="1.0" encoding="UTF-8"?>
<package version="3.0" unique-identifier="id" xmlns="http://www.idpf.org/2007/opf">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:uuid:{identifier}</dc:identifier>
<dc:title>{escape(book_title)}</dc:title><dc:creator>InkLab</dc:creator><dc:language>en</dc:language>
<meta property="dcterms:modified">2026-12-25T00:00:00Z</meta></metadata>
<manifest><item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>
{''.join(items)}</manifest><spine>{''.join(spine)}</spine></package>''')

write_epub("The-Crossing", "The Crossing", "ef952ffa-919c-4486-8d28-fb9896a27304", chapters)
for slug, identifier in [
    ("The-Night-Train", "f650fcb2-b60d-4412-b88e-57fc89557348"),
    ("Windfall", "b48e127e-66cb-40a0-85a3-2a9a946f62a2"),
]:
    text = (out / (slug + ".txt")).read_text(encoding="utf-8").strip()
    sections = re.split(r"\n{2,}(?=\d{2}  )", text)
    assert len(sections) == 4
    contents = [section[4:].split("\n\n", 1) for section in sections]
    write_epub(slug, slug.replace("-", " "), identifier, contents)
