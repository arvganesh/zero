function library() {
  const root = $('#library')
  root.innerHTML =
    '<div class="mainwrap"><div class="kicker">ON THIS DEVICE</div><div class="row sectiontitle"><h1>Your library</h1><button class="outline" data-action="transfer">' +
    icon('wifi') +
    'Wireless inbox</button></div><p class="subtitle">Open or drop a UTF-8 TXT or DRM-free EPUB up to 12 MiB. Imported text and progress stay in this browser.</p><div id="shelf"></div><p class="caption">Text-only EPUB support. Images, scripts and publisher styles are omitted. Clear a local copy from its book menu.</p></div>'
  books.forEach((b, i) => {
    const card = document.createElement('article')
    const pct = records[b.id]?.pct || 0
    card.innerHTML =
      '<button class="cover" aria-label="Read ' +
      esc(b.title) +
      '"><span class="coverName">' +
      esc(b.title) +
      '</span><canvas width="840" height="340"></canvas><span class="coverLabel">' +
      (i === 0 ? 'ZERO EDITIONS' : i === 1 ? 'ARM64  /  1 BIT' : 'LOCAL EDITION') +
      '</span></button><div class="row"><button class="bookLink">' +
      esc(b.title) +
      '</button><button title="Book menu" class="icon options" aria-label="Book menu">•••</button></div><p class="caption">' +
      esc(b.author) +
      '</p><div class="bookProgress"><b style="width:' +
      pct +
      '%"></b></div><p class="caption">' +
      (pct ? pct + '% read' : 'New book') +
      '</p>'
    $('#shelf').append(card)
    const canvas = card.querySelector('canvas')
    const [bg, fg] = [
      ['#164f41', '#f7eaca'],
      ['#23313a', '#e4ddc9'],
      ['#af542f', '#fff1da'],
      ['#dbc89d', '#1d4339'],
    ][i % 4]
    card.querySelector('.cover').style.cssText = 'background:' + bg + ';color:' + fg
    engraving(canvas.getContext('2d'), 31 + i, fg, bg)
    card.querySelector('.cover').onclick = card.querySelector('.bookLink').onclick = () => openBook(b)
    card.querySelector('.options').onclick = () => {
      show(
        b.title,
        '<p>' +
          esc(b.author) +
          '</p><button class="primary" id="readNow">Read book</button> ' +
          (!b.fixture
            ? '<button class="outline" id="plain">Export TXT</button> <button class="outline" id="pocket">Pocket HTML</button><p>Pocket HTML keeps the chapter links and text. It works offline without JavaScript or WebAssembly.</p>'
            : '') +
          (i >= 2 ? '<p><button class="small" id="remove">Remove from this browser</button></p>' : ''),
      )
      $('#readNow').onclick = () => {
        dlg.close()
        openBook(b)
      }
      if (!b.fixture) $('#pocket').onclick = () => exportPocket(b)
      if (!b.fixture)
        $('#plain').onclick = () =>
          download(
            b.title.replace(/[^\p{L}\p{N} -]/gu, '_') + '.txt',
            b.chapters.map((c) => c.title + '\n\n' + c.text).join('\n\n'),
          )
      if (i >= 2)
        $('#remove').onclick = async () => {
          if (
            !confirm(
              'Remove the local copy, bookmarks and position? Your original file will stay on disk.',
            )
          )
            return
          try {
            await bookStore('delete', b.id)
          } catch {
            toast('Storage unavailable. Could not confirm removal.')
            return
          }
          books.splice(i, 1)
          delete records[b.id]
          persist()
          dlg.close()
          if (book.id === b.id) {
            openBook(builtIn)
            view('library')
          } else library()
        }
    }
  })
}
async function init() {
  const active = load('active', 'crossing')
  openBook(builtIn)
  try {
    const stored = await bookStore('getAll')
    for (const b of stored)
      if (typeof b.id === 'string' && /^[a-f0-9]{64}$/.test(b.id) && !books.some((x) => x.id === b.id))
        books.push(b)
  } catch {}
  const b = books.find((x) => x.id === active)
  if (b && b !== builtIn && book === builtIn && currentView === 'reader' && kernel.stats(0) === 1)
    openBook(b)
  if (currentView === 'library') library()
  document.body.dataset.ready = 'true'
}
