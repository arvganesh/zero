"""Small, generated EPUBs. The first chapter contains content that must stay inert."""
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
from pathlib import Path
from struct import pack_into

def fixture():
    data=BytesIO()
    with ZipFile(data,'w',compression=ZIP_DEFLATED) as z:
        z.writestr('mimetype','application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="OPS/package.opf"/></rootfiles></container>')
        z.writestr('OPS/package.opf','''<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>Five Isles &amp; the Sea</dc:title><dc:creator>Island Press</dc:creator></metadata>
          <manifest><item id="a" href="text/a.xhtml" media-type="application/xhtml+xml"/>
          <item id="b" href="b.xhtml" media-type="application/xhtml+xml"/></manifest>
          <spine><itemref idref="b"/><itemref idref="a"/></spine></package>''')
        z.writestr('OPS/text/a.xhtml','<html><body><h1>End</h1><p>Last sentence.</p></body></html>')
        z.writestr('OPS/b.xhtml','''<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Begin</h1>
        <p>The first chapter é 漢字.</p><script>window.bookCodeRan = true</script>
        <img src="https://example.invalid/pixel"/><p>&lt;svg onload=alert(9)&gt;</p></body></html>''')
    return data.getvalue()

if __name__=='__main__':
    data=fixture()
    Path('target/sample.epub').write_bytes(data)
    broken=bytearray(data)
    pack_into('<I',broken,broken.rindex(b'PK\x01\x02')+24,5)
    Path('target/broken.epub').write_bytes(broken)
