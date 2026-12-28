// Books are inert, normalized Unicode text. Never attach publisher DOM to the page.
// Parse only XML metadata and linear spine XHTML. Enforce limits on actual inflated
// output as well as the sizes in the central directory.
const MiB = 1048576
function checked(ok, message = 'The EPUB container is incomplete or unsupported.') {
  if (!ok) throw new Error(message)
}
const utf8 = new TextDecoder('utf-8', { fatal: true })
function xml(source) {
  checked(!/<!ENTITY|<!DOCTYPE[^>]*\[/i.test(source), 'Internal XML declarations are unsupported.')
  const doc = new DOMParser().parseFromString(
    source.replace(/<!DOCTYPE[^>]*>/i, '').replace(/&nbsp;/g, '&#160;'),
    'application/xml',
  )
  checked(!doc.querySelector('parsererror'), 'Cannot read the XML in this EPUB.')
  return doc
}
function nodes(root, name) {
  return [...root.getElementsByTagNameNS('*', name)]
}
function clean(s) {
  return (s || '').replace(/\s+/gu, ' ').trim()
}
function zipPath(base, link) {
  checked(link && !/^[a-zA-Z]+:|^[\\/]|\\/.test(link))
  const segments = base.split('/').slice(0, -1)
  for (const part of decodeURIComponent(link.split('#')[0]).split('/')) {
    if (part === '..') {
      checked(segments.length)
      segments.pop()
    } else if (part !== '.' && part) segments.push(part)
  }
  return segments.join('/')
}
function zip(bytes) {
  const d = new DataView(bytes.buffer, bytes.byteOffset, bytes.length)
  const u16 = (i) => d.getUint16(i, true),
    u32 = (i) => d.getUint32(i, true)
  let i = bytes.length - 22
  for (; i >= Math.max(0, bytes.length - 65557); --i)
    if (u32(i) === 0x06054b50 && i + 22 + u16(i + 20) === bytes.length) break
  checked(i >= 0 && u32(i) === 0x06054b50 && u32(i + 4) === 0)
  const n = u16(i + 10)
  checked(n > 0 && n <= 4096 && u16(i + 8) === n)
  const dir = new Map()
  i = u32(i + 16)
  for (let j = 0; j < n; j++) {
    checked(u32(i) === 0x02014b50)
    const key = utf8.decode(bytes.slice(i + 46, i + 46 + u16(i + 28)))
    checked(!dir.has(key) && !key.includes('\0'))
    dir.set(key, {
      flags: u16(i + 8),
      method: u16(i + 10),
      start: u32(i + 42),
      size: u32(i + 20),
      raw: u32(i + 24),
      crc: u32(i + 16),
    })
    i += 46 + u16(i + 28) + u16(i + 30) + u16(i + 32)
  }
  const crc = Uint32Array.from({ length: 256 }, (_, i) => {
    let a = i
    for (let k = 0; k < 8; k++) a = a & 1 ? (a >>> 1) ^ 0xedb88320 : a >>> 1
    return a
  })
  let left = 14 * MiB
  return async (key) => {
    const e = dir.get(key)
    checked(e && u32(e.start) === 0x04034b50)
    checked(
      !(e.flags & 1) && [0, 8].includes(e.method),
      'Only unencrypted stored or Deflate EPUB text is supported.',
    )
    checked(e.raw <= Math.min(3 * MiB, left), 'This book exceeds the decompressed text limit.')
    const start = e.start + 30 + u16(e.start + 26) + u16(e.start + 28)
    checked(start + e.size <= bytes.length)
    const raw = bytes.subarray(start, start + e.size)
    const stream = new Blob([raw]).stream()
    const reader = (
      e.method === 8 ? stream.pipeThrough(new DecompressionStream('deflate-raw')) : stream
    ).getReader()
    let written = 0,
      valueCrc = -1
    const out = new Uint8Array(e.raw)
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      if (value.length + written > e.raw) {
        await reader.cancel()
        throw new Error('EPUB data exceeds its declared size.')
      }
      out.set(value, written)
      written += value.length
      left -= value.length
      for (const v of value) valueCrc = (valueCrc >>> 8) ^ crc[(valueCrc ^ v) & 255]
    }
    checked(
      written === e.raw && (valueCrc ^ -1) >>> 0 === e.crc,
      'This book failed its integrity check.',
    )
    return utf8.decode(out)
  }
}
async function epub(bytes) {
  const get = zip(bytes)
  checked((await get('mimetype')).trim() === 'application/epub+zip')
  const container = xml(await get('META-INF/container.xml'))
  const path = nodes(container, 'rootfile')[0]?.getAttribute('full-path')
  const opf = xml(await get(path)),
    manifest = new Map()
  for (const item of nodes(opf, 'item')) manifest.set(item.getAttribute('id'), item)
  const chapters = []
  const spine = nodes(opf, 'itemref')
  checked(spine.length <= 512, 'At most 512 spine entries are supported.')
  let total = 0
  for (const ref of spine) {
    const item = manifest.get(ref.getAttribute('idref'))
    if (!item || !['application/xhtml+xml', 'text/html'].includes(item.getAttribute('media-type')))
      continue
    const section = xml(await get(zipPath(path, item.getAttribute('href'))))
    const body = nodes(section, 'body')[0]
    if (!body) continue
    for (const node of [...body.getElementsByTagName('*')]) {
      if (
        [
          'script',
          'style',
          'svg',
          'math',
          'iframe',
          'object',
          'template',
          'noscript',
          'audio',
          'video',
          'canvas',
        ].includes(node.localName.toLowerCase())
      )
        node.remove()
      else if (
        ['br', 'p', 'h1', 'h2', 'h3', 'h4', 'li', 'blockquote', 'section', 'div', 'tr'].includes(
          node.localName,
        )
      )
        node.after('\n')
    }
    const head = nodes(body, 'h1')[0] || nodes(body, 'h2')[0]
    const title =
      clean(head?.textContent || nodes(section, 'title')[0]?.textContent).slice(0, 160) ||
      'Section ' + (chapters.length + 1)
    head?.remove()
    const text = body.textContent.split('\n').map(clean).filter(Boolean).join('\n')
    total += text.length
    checked(total <= 2000000, 'The book exceeds the two-million-character limit.')
    if (text) chapters.push({ title, text })
  }
  checked(chapters.length, 'No readable XHTML chapters found. Use a reflowable, DRM-free book.')
  return {
    chapters,
    title: clean(nodes(opf, 'title')[0]?.textContent).slice(0, 150),
    author: clean(nodes(opf, 'creator')[0]?.textContent).slice(0, 140) || 'Imported EPUB',
  }
}
async function bookStore(op, arg) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(isSimulator ? 'inklab-simulator-v1' : 'inklab-reader-v1', 1)
    req.onupgradeneeded = () => req.result.createObjectStore('books', { keyPath: 'id' })
    req.onerror = () => reject(req.error)
    req.onsuccess = () => {
      const db = req.result,
        tx = db.transaction('books', op === 'getAll' ? 'readonly' : 'readwrite')
      const result = tx.objectStore('books')[op](arg)
      tx.oncomplete = () => {
        db.close()
        resolve(result.result)
      }
      tx.onabort = () => {
        db.close()
        reject(tx.error)
      }
    }
  })
}
let importing = false
async function importBook(file) {
  if (!file || importing) return
  importing = true
  try {
    checked(file.size && file.size <= 12 * MiB, 'Choose a nonempty TXT or EPUB up to 12 MiB.')
    checked(/\.(txt|epub)$/i.test(file.name), 'Choose a .txt or .epub file.')
    toast('Opening book…')
    const bytes = new Uint8Array(await file.arrayBuffer())
    const id = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (v) =>
      v.toString(16).padStart(2, '0'),
    ).join('')
    const existing = books.find((b) => b.id === id)
    if (existing) {
      openBook(existing)
      toast('Opened from your library')
      return
    }
    const fallback = file.name.replace(/\.[^.]+$/, '').slice(0, 150)
    let b
    if (/\.txt$/i.test(file.name)) {
      const text = utf8.decode(bytes).trim()
      checked(
        text.length && text.length <= 2000000 && !text.includes('\0'),
        'Choose UTF-8 text up to two million characters.',
      )
      b = { title: fallback, author: 'Imported text', chapters: [{ title: fallback, text }] }
    } else b = await epub(bytes)
    b.id = id
    b.title = b.title || fallback
    for (const section of b.chapters) {
      for (const word of section.text.matchAll(/\S+/gu)) {
        checked(word[0].length <= 16384, 'This book contains an unusually long word.')
      }
    }
    books.push(b)
    openBook(b)
    try {
      await bookStore('put', b)
      toast('Saved in this browser only')
    } catch {
      toast('Opened for this session. Browser storage is unavailable.')
    }
  } catch (e) {
    show(
      'Couldn’t open this book',
      '<p>' +
        esc(e.message) +
        '</p><p>Try UTF-8 plain text or a text-based, DRM-free EPUB. Your current book stays in the library.</p>',
    )
  } finally {
    importing = false
  }
}
function choose() {
  dlg.close()
  $('#upload').value = ''
  $('#upload').click()
}
$('#upload').onchange = (e) => importBook(e.target.files[0])
document.addEventListener('dragover', (e) => {
  e.preventDefault()
  $('#drop').hidden = false
})
document.addEventListener('dragleave', (e) => {
  if (!e.relatedTarget) $('#drop').hidden = true
})
document.addEventListener('drop', (e) => {
  e.preventDefault()
  $('#drop').hidden = true
  dlg.close()
  importBook(e.dataTransfer.files[0])
})
function wireless() {
  show(
    'Wireless inbox',
    '<p>Send a book to this Mac over trusted Wi-Fi. The inbox is off until you start it from the Zero project folder.</p><h3>1 &nbsp; Pair your phone</h3><p>Replace the sample address with this Mac’s private Wi-Fi IPv4 address. Run in Terminal with Python 3.11+, OpenSSL and Swift.</p><code>python3 transfer.py --lan 192.168.1.42 --qr</code><h3>2 &nbsp; Send one book</h3><p>Scan the terminal QR. Verify the full certificate fingerprint against the Mac before trusting the page. If you cannot verify it, use the pinned computer sender in docs/transfer.md instead. The receiver closes after one file or five minutes.</p><h3>3 &nbsp; Open the download</h3><p>Choose your book under Downloads → Zero Inbox. Only open trusted files. Text and progress are saved in this browser.</p><button class="primary" data-action="open">Choose received book</button>',
  )
}
document.addEventListener('click', (e) => {
  const act = e.target.closest('[data-action]')?.dataset.action
  if (act === 'open') choose()
  if (act === 'transfer') wireless()
})
