// Passage positions survive a reflow. Chapter-first and search navigation are
// separate so opening the map never renders the whole book into pixel buffers.
function findText() {
  if (book.fixture) {
    toast('Search is available for text books.')
    return
  }
  show(
    'Find in book',
    '<input type="search" id="query" maxlength="100" aria-label="Find text" placeholder="Search this book…" autocomplete="off"><div id="matches"></div>',
  )
  const input = $('#query'),
    list = $('#matches')
  input.focus()
  let timer
  input.oninput = () => {
    clearTimeout(timer)
    timer = setTimeout(() => {
      let q = input.value.trim()
      if (!q) {
        list.innerHTML = ''
        return
      }
      const escaped = Array.from(q)
        .map((ch) => '\\u{' + ch.codePointAt(0).toString(16) + '}')
        .join('')
      const re = new RegExp(escaped, 'giu')
      const found = []
      let base = 0
      for (const ch of book.chapters) {
        for (const hit of ch.text.matchAll(re)) {
          const at = base + hit.index
          found.push({
            at,
            before: ch.text.slice(Math.max(0, hit.index - 38), hit.index),
            match: hit[0],
            after: ch.text.slice(hit.index + hit[0].length, hit.index + hit[0].length + 48),
          })
          if (found.length >= 60) break
        }
        if (found.length >= 60) break
        base += ch.text.length + 1
      }
      list.innerHTML =
        '<p>' +
        (!found.length
          ? 'No matches'
          : found.length === 60
            ? 'First 60 matches'
            : found.length + ' result' + (found.length === 1 ? '' : 's')) +
        '</p>'
      for (const f of found) {
        const n = pageFor(f.at)
        const b = document.createElement('button')
        b.className = 'tocItem'
        b.innerHTML =
          '<div>' +
          esc(f.before) +
          '<mark>' +
          esc(f.match) +
          '</mark>' +
          esc(f.after) +
          '</div><span>p. ' +
          (n + 1) +
          '</span>'
        b.onclick = () => {
          dlg.close()
          go(n)
        }
        list.append(b)
      }
    }, 110)
  }
}
$('#find').onclick = findText
function mapPage() {
  show(
    'Book map',
    '<p>Jump to any passage. Green marks your page, orange marks bookmarks and pale green shows cached pages.</p><div id="pageMap"></div>',
  )
  const target = $('#pageMap'),
    marked = new Set(record().marks.map(pageFor)),
    cached = new Set()
  for (let s = 0; s < pref.slots; s++) cached.add((kernel.resident(s) & 0x7fffffff) - 1)
  let first = Math.floor(index / 160) * 160
  function draw() {
    const end = Math.min(first + 160, pages.length)
    target.innerHTML =
      '<div class="row"><button id="batchBack" class="icon" aria-label="Previous group">' +
      icon('left') +
      '</button><span>Pages ' +
      (first + 1) +
      ' – ' +
      end +
      '</span><button id="batchNext" class="icon" aria-label="Next group">' +
      icon('right') +
      '</button></div>'
    $('#batchBack').disabled = first === 0
    $('#batchNext').disabled = end === pages.length
    $('#batchBack').onclick = () => {
      first -= 160
      draw()
    }
    $('#batchNext').onclick = () => {
      first += 160
      draw()
    }
    let group
    for (let n = first; n < end; n++) {
      if (n === first || pages[n - 1].chapter !== pages[n].chapter) {
        const h = document.createElement('h3')
        h.textContent = chapterName(n)
        group = document.createElement('div')
        group.className = 'pageTiles'
        target.append(h, group)
      }
      const b = document.createElement('button')
      b.textContent = n + 1
      b.className =
        (n === index ? 'now' : cached.has(n) ? 'ready' : '') + (marked.has(n) ? ' flagged' : '')
      b.title = 'Page ' + (n + 1) + (marked.has(n) ? ' · Bookmark' : '')
      b.onclick = () => {
        dlg.close()
        go(n)
      }
      group.append(b)
    }
  }
  draw()
}
$('#map').onclick = mapPage
// Active plain text only. No reader state, filenames, scripts or network links.
function exportPocket(b) {
  const title = esc(b.title)
  const body = b.chapters
    .map(
      (c, i) =>
        '<section id="c' +
        i +
        '"><h2>' +
        esc(c.title) +
        '</h2><p>' +
        esc(c.text).replaceAll('\n', '</p><p>') +
        '</p><a href="#top">Contents</a></section>',
    )
    .join('')
  const links = b.chapters
    .map((c, i) => '<li><a href="#c' + i + '">' + esc(c.title) + '</a></li>')
    .join('')
  const html =
    '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src ' +
    "'none'; style-src 'unsafe-inline'" +
    '"><title>' +
    title +
    '</title><style>body{margin:6%;max-width:36em;color:#000;background:white;font:125%/1.54 Georgia,serif}h1,h2{line-height:1.13}a{color:inherit}li{margin-bottom:.6em}section{margin:4em 0;page-break-before:always}p{overflow-wrap:break-word}p:empty{display:none}</style></head><body id="top"><h1>' +
    title +
    '</h1><ol>' +
    links +
    '</ol>' +
    body +
    '</body></html>'
  download('Zero-pocket.html', html, 'text/html')
}
