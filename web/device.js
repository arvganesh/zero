// The screen, menus and sleep cover all use the same physical pixel grid.
// Transparent native controls give keyboard users the same targets as taps.
const lamp = choices('lamp', {
  brightness: [12, ...Array.from({ length: 25 }, (_, i) => i)],
  warmth: [5, ...Array.from({ length: 25 }, (_, i) => i)],
  speed: [135, 65, 290],
  interval: [6, 1, 12],
  ghost: [1, 0, 2],
  invert: [false, true],
  motion: [true, false],
})
let state = 'page',
  returnState = 'page',
  section = 0,
  idleHandle,
  down,
  pageAfterWake = 'page'
const plateBook = {
  id: 'plates',
  title: 'Display test',
  author: 'Eight grayscale test pages',
  plates: true,
  chapters: plateNames.map((title) => ({ title, text: '' })),
}
books.splice(1, 0, plateBook)
let controls = [],
  slide = null,
  previewIndex = -1
const glass = $('#glass'),
  touch = $('#touch'),
  ctx = paint
const black = '#1b1c1c',
  white = '#fff',
  gray = '#595959',
  rule = '#b6b6b6'
const sans = '-apple-system,BlinkMacSystemFont,Arial,sans-serif'
const ink = (s, x, y, size = 43, opts = {}) => {
  const { font = sans, weight = 400, color = black, align = 'left', width = W - 140 } = opts
  ctx.fillStyle = color
  ctx.textAlign = align
  ctx.font = weight + ' ' + size + 'px ' + font
  ctx.textBaseline = 'middle'
  ctx.fillText(clipped(ctx, String(s), width), x, y)
}
function box(x, y, w, h, color = white, r = 0, border = null) {
  ctx.beginPath()
  ctx.roundRect(x, y, w, h, r)
  ctx.fillStyle = color
  ctx.fill()
  if (border) {
    ctx.strokeStyle = border
    ctx.lineWidth = 3
    ctx.stroke()
  }
}
function line(y, x = 64, w = W - 128, color = rule) {
  box(x, y, w, 3, color)
}
function glyph(name, x, y, size = 60, color = black, fill = false) {
  ctx.save()
  ctx.translate(x - size / 2, y - size / 2)
  ctx.scale(size / 24, size / 24)
  ctx.lineCap = ctx.lineJoin = 'round'
  ctx.lineWidth = 1.65
  ctx.strokeStyle = ctx.fillStyle = color
  const path = new Path2D(icons[name])
  if (fill) ctx.fill(path)
  ctx.stroke(path)
  ctx.restore()
}
function area(name, x, y, w, h, fn, range = null) {
  controls.push({ name, x, y, w, h, fn, range })
}
function button(name, x, y, w, h, fn, selected = false, label = name) {
  box(x, y, w, h, selected ? black : white, 19, black)
  ink(label, x + w / 2, y + h / 2 + 2, 41, {
    weight: 550,
    align: 'center',
    width: w - 16,
    color: selected ? white : black,
  })
  area(name, x, y, w, h, fn)
}
function picker(label, y, items, value, fn) {
  ink(label, 72, y, 42, { weight: 600 })
  const w = (W - 144 - 22 * (items.length - 1)) / items.length
  items.forEach(([n, v], i) =>
    button(label + ' ' + n, 72 + i * (w + 22), y + 54, w, 106, () => fn(v), v === value, n),
  )
}
function slider(name, y, value, max, fn, min = 0) {
  const left = 101,
    right = W - 101
  ink(name, 72, y, 43, { weight: 600 })
  ink(value, W - 72, y, 44, { align: 'right', weight: 550 })
  const p = left + ((right - left) * (value - min)) / (max - min)
  box(left, y + 93, right - left, 10, '#bcbcbc', 5)
  box(left, y + 93, p - left, 10, black, 5)
  box(p - 30, y + 68, 60, 60, black, 30)
  area(name, left - 31, y + 28, right - left + 62, 140, fn, { min, max, value, left, right })
}
function accessible() {
  const active = document.activeElement?.getAttribute('aria-label')
  const layer = document.createDocumentFragment()
  let nextFocus
  for (const a of controls) {
    const el = document.createElement(a.range ? 'input' : 'button')
    el.setAttribute('aria-label', a.name)
    el.style.cssText =
      'left:' +
      (100 * a.x) / W +
      '%;top:' +
      (100 * a.y) / H +
      '%;width:' +
      (100 * a.w) / W +
      '%;height:' +
      (100 * a.h) / H +
      '%'
    if (a.range) {
      el.type = 'range'
      el.min = a.range.min
      el.max = a.range.max
      el.value = a.range.value
      el.oninput = () => a.fn(el.valueAsNumber)
    } else
      el.onclick = (e) => {
        if (e.detail === 0) a.fn()
      }
    if (a.name === active && touch.contains(document.activeElement)) nextFocus = el
    layer.append(el)
  }
  touch.replaceChildren(layer)
  nextFocus?.focus({ preventScroll: true })
}
function raster(n, slot) {
  if (!book.plates) return drawPage(n, slot, true)
  const canvas = (buffers[slot] ??= paperCanvas(W, H))
  drawPlate(canvas.getContext('2d', { alpha: false }), n + 1)
}
function prepare() {
  clearTimeout(idleHandle)
  if (state !== 'page' || document.hidden || !kernel.candidate()) return
  idleHandle = setTimeout(() => {
    if (state !== 'page' || document.hidden) return
    const p = kernel.candidate()
    if (!p) return
    raster(p - 1, kernel.prefetch())
    prepare()
  }, 48)
}
function setState(s) {
  down = null
  clearPreview()
  track()
  currentView = s === 'page' ? 'reader' : 'device'
  state = s
  document.body.dataset.state = s
  const sleeping = s === 'sleep'
  document.body.classList.toggle('sleeping', sleeping)
  $('#power').setAttribute('aria-label', sleeping ? 'Wake' : 'Sleep')
  for (const b of ['library', 'settings', 'clean']) $('#' + b).disabled = sleeping
  if (s !== 'page') clearTimeout(idleHandle)
}
function turn(n, first = false) {
  if (n < 0 || n >= pages.length || (!first && n === index)) return
  setState('page')
  const val = kernel.turn(n + 1)
  index = n
  last = { slot: val & 255, hit: !!(val & 256) }
  if (!last.hit) raster(index, last.slot)
  const r = record()
  if (!first && pref.tracking) {
    r.turns++
    const day = (days[dateKey()] ??= { seconds: 0, turns: 0 })
    day.turns++
  }
  if (!first) r.pos = pages[index].pos
  r.pct = Math.round(((index + 1) * 100) / pages.length)
  persist()
  $('#spoken').textContent =
    chapterName(index) +
    ' · Page ' +
    (index + 1) +
    ' of ' +
    pages.length +
    ' ' +
    pages[index].lines.map((l) => l.line).join(' ')
  present(first ? 'full' : 'page')
}
function rebuild() {
  clearTimeout(idleHandle)
  for (const b of buffers) if (b) b.width = b.height = 1
  buffers = []
  paginate()
  kernel.reset(pref.slots, pref.mode, pages.length)
  turn(pageFor(record().pos), true)
}
function openBook(b) {
  track()
  book = b
  record()
  store('active', b.id)
  document.title = b.title + ' · Zero Simulator'
  rebuild()
}
const marked = (page = index) => record().marks.some((v) => pageFor(v) === page)
function bookmark(page = index) {
  const r = record()
  if (marked(page)) r.marks = r.marks.filter((v) => pageFor(v) !== page)
  else r.marks.push(pages[page].pos)
  persist()
  present()
}
function jump(n) {
  if (n === index) goScreen('page')
  else turn(n)
}
function goScreen(s, mode = 'ui') {
  if (state === 'sleep' && s !== 'page') return
  if (s === 'display' && state !== 'display') returnState = state
  section = 0
  setState(s)
  present(mode)
}
function back() {
  if (state === 'sleep') power()
  else if (state === 'display') goScreen(returnState)
  else if (['contents', 'marks', 'type', 'stats'].includes(state)) goScreen('menu')
  else if (state !== 'page') goScreen('page')
  else if (document.body.classList.contains('immersive')) immersive()
}
function surface() {
  ctx.drawImage(buffers[last.slot], 0, 0)
  if (!book.fixture && !book.plates) {
    box(0, 1581, W, 99)
    const pct = record().pct
    ink('Page ' + (index + 1) + ' of ' + pages.length, 70, 1623, 31, { color: gray })
    ink(pct + '%', W - 70, 1623, 31, { align: 'right', color: gray })
  }
  if (marked()) {
    ctx.save()
    ctx.translate(W - 146, -5)
    ctx.fillStyle = black
    ctx.fill(new Path2D('M0 0H79V141L40 111L0 141Z'))
    ctx.restore()
  }
}
function read() {
  surface()
  area('Reading menu', 0, 0, W - 206, 240, () => goScreen('menu'))
  area(marked() ? 'Remove bookmark' : 'Bookmark', W - 206, 0, 206, 240, bookmark)
  area('Previous page', 0, 240, 303, H - 240, () => turn(index - 1))
  area('Next page', 303, 240, W - 303, H - 240, () =>
    index + 1 < pages.length ? turn(index + 1) : goScreen('end'),
  )
}
function header(title, close = back) {
  ink(title, 69, 104, 74, { font: 'Georgia,serif', width: W - 270 })
  glyph('x', W - 117, 104, 62)
  area('Close', W - 225, 0, 225, 208, close)
  line(205)
}
function menu() {
  if (slide !== null) {
    pagePreview()
    return
  }
  surface()
  box(0, 0, W, 394)
  glyph('left', 84, 100, 63)
  ink('Library', 137, 100, 45, { weight: 600 })
  area('Library', 0, 0, 356, 193, () => goScreen('library', 'full'))
  const time = new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  ink(time, W / 2, 100, 40, { align: 'center' })
  glyph('bookmark', W - 105, 100, 65, black, marked())
  area(marked() ? 'Remove bookmark' : 'Bookmark', W - 214, 0, 214, 194, bookmark)
  line(191)
  const items = [
    ['Contents', 'list', 'contents'],
    ['Type', 'Aa', 'type'],
    ['Display', 'light', 'display'],
    ['Activity', 'chart', 'stats'],
  ]
  items.forEach(([n, i, s], j) => {
    const x = (W / 4) * (j + 0.5)
    if (i === 'Aa') ink('Aa', x, 263, 67, { font: 'Georgia,serif', align: 'center' })
    else glyph(i, x, 262)
    ink(n, x, 342, 37, { align: 'center', weight: 500 })
    area(n, (j * W) / 4, 194, W / 4, 200, () => goScreen(s))
  })
  line(393, 0, W, black)
  area('Resume reading', 0, 396, W, 929, () => goScreen('page'))
  seekBar(index)
}
// A preview must leave the reading position, Wasm window and usage counters alone.
// Reuse a resident page or one temporary canvas beyond the cache slots.
function previewSource(n) {
  for (let i = 0; i < pref.slots; i++)
    if ((kernel.resident(i) & 0x7fffffff) === n + 1) return buffers[i]
  if (previewIndex !== n) {
    raster(n, pref.slots)
    previewIndex = n
  }
  return buffers[pref.slots]
}
function clearPreview() {
  slide = null
  previewIndex = -1
  if (buffers[pref.slots]) {
    const extra = buffers[pref.slots]
    extra.width = extra.height = 1
    buffers.length = pref.slots
  }
}
function preview(n, rebind = true) {
  if (n < 0 || n >= pages.length || state !== 'menu') return
  if (slide === n && !rebind) return
  slide = n
  present('ui', rebind)
}
function pagePreview() {
  const n = slide
  const resume = () => goScreen('page')
  glyph('left', 81, 87, 66)
  ink('Back to page ' + (index + 1), 132, 88, 44, { weight: 600, width: 580 })
  area('Back to page ' + (index + 1), 0, 0, 715, 171, resume)
  ink('Tap preview to read', W - 68, 88, 38, { color: gray, align: 'right' })
  line(171, 0, W, black)
  box(0, 174, W, 1153, '#dedede')
  const height = 1060,
    width = Math.round((W * height) / H),
    x = Math.round((W - width) / 2),
    y = 220
  box(x - 3, y - 3, width + 6, height + 6, black)
  ctx.drawImage(previewSource(n), x, y, width, height)
  const flag = marked(n)
  box(x + width - 104, y, 104, 116, white)
  glyph('bookmark', x + width - 52, y + 60, 65, black, flag)
  area(flag ? 'Remove preview bookmark' : 'Bookmark preview', x + width - 138, y, 138, 148,
    () => bookmark(n))
  area('Read page ' + (n + 1) + ' · ' + chapterName(n), x, y, width, height, () => jump(n))
  if (n > 0) {
    glyph('left', x / 2, 750, 76)
    area('Previous preview', 0, y, x, height, () => preview(n - 1))
  }
  if (n < pages.length - 1) {
    glyph('right', W - x / 2, 750, 76)
    area('Next preview', x + width, y, x, height, () => preview(n + 1))
  }
  seekBar(n)
}
function seekBar(n) {
  box(0, 1327, W, H - 1327)
  line(1326, 0, W, black)
  ink(chapterName(n), 72, 1407, 46, { weight: 600, width: 800 })
  ink(n + 1 + ' / ' + pages.length, W - 72, 1407, 40, { align: 'right' })
  const x = 94 + ((W - 188) * n) / Math.max(1, pages.length - 1)
  box(94, 1504, W - 188, 10, '#aaa', 5)
  box(94, 1504, x - 94, 10, black, 5)
  box(x - 30, 1479, 60, 60, black, 30)
  area('Page', 50, 1444, W - 100, 131, (v) => preview(v - 1), {
    min: 1,
    max: pages.length,
    value: n + 1,
    left: 94,
    right: W - 94,
    seek: true,
  })
  const chapter = pages[n].chapter
  if (chapter) ink('‹  Previous chapter', 72, 1611, 37)
  if (chapter + 1 < book.chapters.length)
    ink('Next chapter  ›', W - 72, 1611, 37, { align: 'right' })
  if (chapter)
    area('Previous chapter', 0, 1575, W / 2, 105, () => preview(sectionStarts[chapter - 1]))
  if (chapter + 1 < book.chapters.length)
    area('Next chapter', W / 2, 1575, W / 2, 105, () => preview(sectionStarts[chapter + 1]))
}
function paging(length, per) {
  const total = Math.max(1, Math.ceil(length / per))
  if (total <= 1) return
  line(1519)
  ink(section + 1 + ' of ' + total, W / 2, 1605, 41, { align: 'center' })
  for (const delta of [-1, 1]) {
    const x = delta < 0 ? 135 : W - 135
    const next = section + delta
    if (next < 0 || next >= total) continue
    glyph(delta < 0 ? 'left' : 'right', x, 1605, 60)
    area(delta < 0 ? 'Previous group' : 'Next group', x - 100, 1520, 200, 160, () => {
      section = next
      present()
    })
  }
}
function listPages() {
  const saved = state === 'marks'
  header(book.title)
  button('Chapters', 70, 258, 547, 115, () => goScreen('contents'), !saved)
  button('Bookmarks', 647, 258, 547, 115, () => goScreen('marks'), saved)
  const entries = saved
    ? [...new Set(record().marks.map(pageFor))].sort((a, b) => a - b)
    : sectionStarts
  if (!entries.length) {
    glyph('bookmark', W / 2, 703, 98)
    ink('No bookmarks yet', W / 2, 847, 65, { font: 'Georgia,serif', align: 'center' })
    ink('Tap the top right of a page to save it.', W / 2, 962, 42, { align: 'center' })
  }
  entries.slice(section * 8, section * 8 + 8).forEach((n, i) => {
    const y = 428 + i * 133
    const active = saved ? n === index : pages[index].chapter === pages[n].chapter
    ink(chapterName(n), 77, y + 60, 46, { weight: active ? 700 : 400, width: 935 })
    ink(n + 1, W - 77, y + 60, 40, { align: 'right', weight: active ? 700 : 400 })
    line(y + 127)
    area('Go to page ' + (n + 1) + ' · ' + chapterName(n), 54, y, W - 108, 129, () => jump(n))
  })
  paging(entries.length, 8)
}
function changeType(k, v) {
  if (pref[k] === v) return
  pref[k] = v
  rebuild()
  goScreen('type')
}
function typeMenu() {
  header('Page settings')
  if (book.fixture || book.plates) {
    ink('Test pages have fixed dimensions and type.', 72, 372, 47)
    button('Return to book', 72, 534, W - 144, 119, () => goScreen('page'))
    return
  }
  picker(
    'Typeface',
    301,
    [
      ['Georgia', 'Georgia'],
      ['Palatino', 'Palatino'],
      ['Sans', 'Arial'],
    ],
    pref.font,
    (v) => changeType('font', v),
  )
  picker(
    'Size',
    554,
    [
      ['XS', 30],
      ['S', 33],
      ['M', 36],
      ['L', 40],
      ['XL', 45],
      ['XXL', 51],
    ],
    pref.size,
    (v) => changeType('size', v),
  )
  line(800)
  ink('Preview', 72, 895, 43, { weight: 550 })
  ctx.save()
  ctx.beginPath()
  ctx.rect(0, 958, W, 445)
  ctx.clip()
  let y = 1019
  const preview = pages[index].lines
  for (const l of preview) {
    ink(l.line, 96, y, pref.size * 1.25, { font: pref.font + ',serif', width: W - 192 })
    y += pref.size * 1.85
    if (y > 1380) break
  }
  ctx.restore()
  button('Done', 72, 1460, W - 144, 135, () => goScreen('page'), true)
}
function setting(k, v) {
  lamp[k] = v
  store('lamp', lamp)
  present(k === 'invert' ? 'full' : 'ui')
}
function displayMenu() {
  header('Display')
  slider('Brightness', 299, lamp.brightness, 24, (v) => setting('brightness', v))
  slider('Warmth', 510, lamp.warmth, 24, (v) => setting('warmth', v))
  picker(
    'Full refresh',
    744,
    [
      ['Every turn', 1],
      ['Every 6', 6],
      ['Every 12', 12],
    ],
    lamp.interval,
    (v) => setting('interval', v),
  )
  picker(
    'Page turn',
    968,
    [
      ['Fast', 65],
      ['Regular', 135],
      ['Slow', 290],
    ],
    lamp.speed,
    (v) => setting('speed', v),
  )
  picker(
    'Ghosting',
    1192,
    [
      ['Faint', 0],
      ['Normal', 1],
      ['Strong', 2],
    ],
    lamp.ghost,
    (v) => setting('ghost', v),
  )
  button(
    'Dark mode',
    72,
    1443,
    545,
    128,
    () => setting('invert', !lamp.invert),
    lamp.invert,
    'Dark mode  ' + (lamp.invert ? 'On' : 'Off'),
  )
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
  if (!reduced)
    button(
      'Flash effect',
      647,
      1443,
      545,
      128,
      () => setting('motion', !lamp.motion),
      lamp.motion,
      'Effects  ' + (lamp.motion ? 'On' : 'Off'),
    )
  else ink('Reduced motion', 922, 1507, 40, { align: 'center' })
}
function statsMenu() {
  header('Reading activity')
  ink(book.title, 72, 330, 55, { font: 'Georgia,serif' })
  const r = record()
  const mins = Math.round(r.seconds / 60)
  const fields = [
    ['Progress', r.pct + '%'],
    ['Page turns', r.turns],
    ['Reading time', mins + ' min'],
    ['Bookmarks', r.marks.length],
    ['Cache hits', kernel.stats(1) + ' / ' + kernel.stats(0)],
    ['Pages drawn', kernel.stats(2)],
  ]
  fields.forEach(([title, value], i) => {
    ink(title, 72, 508 + i * 130, 43)
    ink(value, W - 72, 508 + i * 130, 45, { weight: 600, align: 'right' })
    line(569 + i * 130)
  })
  ink('Cache counts reset each time the book is laid out.', 72, 1311, 38, { color: gray })
  ink('Reading activity stays in this browser.', 72, 1383, 38, { color: gray })
  button(
    'Track reading',
    72,
    1470,
    W - 144,
    122,
    () => {
      pref.tracking = !pref.tracking
      persist()
      present()
    },
    pref.tracking,
    'Track reading  ' + (pref.tracking ? 'On' : 'Off'),
  )
}
function shelf() {
  header('Library', () => goScreen('page', 'full'))
  books.slice(section * 4, section * 4 + 4).forEach((b, i) => {
    const y = 246 + i * 259
    const coverBlack = (section * 4 + i) % 2 === 0
    const fg = coverBlack ? white : black,
      bg = coverBlack ? black : white
    box(76, y, 160, 211, bg, 5, black)
    ctx.save()
    ctx.translate(89, y + 100)
    ctx.scale(0.158, 0.158)
    engraving(ctx, section * 4 + i + 1, fg, bg)
    ctx.restore()
    ink(b.title[0], 156, y + 55, 60, { font: 'Georgia,serif', color: fg, align: 'center' })
    ink(b.title, 296, y + 44, 50, { font: 'Georgia,serif', width: 822 })
    ink(b.author, 296, y + 113, 37, { color: gray, width: 812 })
    const pct = records[b.id]?.pct
    ink(b === book ? 'Reading  ·  ' + pct + '%' : pct ? pct + '%' : 'New', 296, y + 179, 36, {
      weight: 550,
    })
    glyph('right', W - 101, y + 100, 48)
    area('Read ' + b.title, 57, y, W - 114, 211, () => openBook(b))
    line(y + 233)
  })
  button('Open book', 72, 1322, W - 144, 130, choose, true, '+   Open EPUB or TXT')
  paging(books.length, 4)
}
function cover() {
  // The image stays visible after the simulated front light turns off.
  box(0, 0, W, H, black)
  box(44, 44, W - 88, H - 88, black, 0, '#aaa')
  ink('I N K L A B', W / 2, 229, 43, { align: 'center', color: white, weight: 500 })
  ink(book.title, W / 2, 466, 100, {
    font: 'Georgia,serif',
    align: 'center',
    color: white,
    width: W - 190,
  })
  ctx.save()
  ctx.translate(113, 670)
  ctx.scale(1.235, 1.235)
  engraving(ctx, 1 + pages[index].chapter, white, black)
  ctx.restore()
  ink('Page ' + (index + 1) + '   ·   ' + record().pct + '%', W / 2, 1272, 45, {
    align: 'center',
    color: white,
  })
  ink('Press the power button to wake', W / 2, 1487, 37, { align: 'center', color: '#ddd' })
}
function endPage() {
  glyph('book', W / 2, 380, 122)
  ink('The end', W / 2, 598, 98, { font: 'Georgia,serif', align: 'center' })
  ink(book.title, W / 2, 738, 49, { align: 'center' })
  button('Back to library', 139, 980, W - 278, 139, () => goScreen('library'), true)
  button('Start again', 139, 1164, W - 278, 139, () => jump(0))
  button('Last page', 139, 1348, W - 278, 139, () => goScreen('page'))
}
const renderState = {
  page: read,
  menu,
  contents: listPages,
  marks: listPages,
  type: typeMenu,
  display: displayMenu,
  stats: statsMenu,
  library: shelf,
  sleep: cover,
  end: endPage,
}
function present(mode = 'ui', rebind = true) {
  controls = []
  box(0, 0, W, H)
  renderState[state]()
  if (rebind) accessible()
  panel.draw(mode)
  if (state === 'page') prepare()
}
function power() {
  if (state === 'sleep') setState(pageAfterWake)
  else {
    pageAfterWake = state
    setState('sleep')
  }
  present('full')
}
function immersive() {
  const on = document.body.classList.toggle('immersive')
  $('#zoom').setAttribute('aria-pressed', String(on))
  if (on) toast('Press F or double-tap the lower bezel to exit')
}
function room() {
  const on = document.body.classList.toggle('dark')
  $('#room').innerHTML = icon(on ? 'eye' : 'moon')
  $('#room').setAttribute('aria-pressed', String(on))
  panel.light()
}
function help() {
  show(
    'Using the simulator',
    '<p>Tap the top for the reading menu. Tap the left edge to go back or tap elsewhere to advance. Swipe across the screen to turn pages.</p>' +
      '<p>Swipe down from the top for display settings. Swipe up from the bottom to preview pages. Drag the slider, then tap a preview to read or go back to keep your place.</p>' +
      '<p>Tap the upper right corner to bookmark. The raised button on the top edge puts the device to sleep.</p>' +
      [
        ['← →', 'Turn pages'],
        ['M', 'Reading menu'],
        ['L', 'Library'],
        ['D', 'Display settings'],
        ['B', 'Bookmark'],
        ['R', 'Clear ghosting'],
        ['P', 'Sleep or wake'],
        ['N', 'Room lighting'],
        ['F', 'Toggle immersive view'],
        ['Esc', 'Go back'],
      ]
        .map(([key, text]) => '<div class="row">' + text + '<kbd>' + key + '</kbd></div>')
        .join('') +
      '<p class="caption">This is a local Zero simulation. Gray levels, refresh timing, ghosting and light are approximations. Turn off Effects under Display to skip flashes. Imported text, bookmarks and activity stay in this browser.</p><button class="primary" data-action="open">Open EPUB or TXT</button>',
  )
}
function point(e) {
  const r = glass.getBoundingClientRect()
  return { x: ((e.clientX - r.left) / r.width) * W, y: ((e.clientY - r.top) / r.height) * H }
}
function scrub(a, x, commit) {
  const { left, right, min, max, seek } = a.range
  const v = min + Math.round((max - min) * Math.min(1, Math.max(0, (x - left) / (right - left))))
  if (seek) {
    preview(v - 1, commit)
  } else if (commit || down?.last !== v) {
    if (down) down.last = v
    a.fn(v)
  }
}
glass.onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0 || state === 'sleep') return
  e.preventDefault()
  const { x, y } = point(e)
  const a = controls.find((a) => x >= a.x && x <= a.x + a.w && y >= a.y && y <= a.y + a.h)
  down = { x, y, a, id: e.pointerId, state }
  glass.setPointerCapture(e.pointerId)
  if (a?.range) scrub(a, x, false)
}
glass.onpointermove = (e) => {
  if (down?.id !== e.pointerId || !down.a?.range) return
  scrub(down.a, point(e).x, false)
}
glass.onpointercancel = () => {
  down = null
  if (slide !== null) {
    clearPreview()
    present()
  }
}
glass.onpointerup = (e) => {
  if (!down || down.id !== e.pointerId) return
  if (down.state !== state) {
    down = null
    slide = null
    return
  }
  const start = down
  down = null
  const { x, y } = point(e)
  const dx = x - start.x,
    dy = y - start.y
  if (start.a?.range) {
    scrub(start.a, x, true)
    return
  }
  if (Math.abs(dx) > 130 && Math.abs(dx) > Math.abs(dy)) {
    if (state === 'page') {
      if (dx < 0 && index === pages.length - 1) goScreen('end')
      else turn(index + (dx < 0 ? 1 : -1))
    } else if (state === 'menu' && slide !== null) preview(slide + (dx < 0 ? 1 : -1))
    else if (['contents', 'marks', 'library'].includes(state))
      controls.find((a) => a.name === (dx < 0 ? 'Next group' : 'Previous group'))?.fn()
    return
  }
  if (Math.abs(dy) > 145) {
    if (dy > 0 && state === 'page' && start.y <= 240) goScreen('display')
    else if (dy < 0 && state === 'page' && start.y >= H - 240) {
      setState('menu')
      preview(index)
    } else if ((state === 'display' && dy < 0) || state === 'menu') back()
    return
  }
  if (Math.abs(dx) < 100 && Math.abs(dy) < 110) start.a?.fn()
}
$('#power').onclick = power
$('#library').onclick = () => (state === 'library' ? back() : goScreen('library', 'full'))
$('#settings').onclick = () => (state === 'display' ? back() : goScreen('display'))
$('#room').onclick = room
$('#zoom').onclick = immersive
$('#clean').onclick = () => present('full')
$('#help').onclick = help
let lastTap = -Infinity
$('#device').addEventListener('pointerup', (e) => {
  if (e.target !== $('#device') || e.clientY < glass.getBoundingClientRect().bottom) return
  const now = performance.now()
  if (now - lastTap < 380) {
    immersive()
    lastTap = -Infinity
  } else lastTap = now
})
document.addEventListener('keydown', (e) => {
  if (dlg.open || e.metaKey || e.ctrlKey || e.altKey) return
  const k = e.key.length === 1 ? e.key.toLowerCase() : e.key
  if (e.target.tagName === 'INPUT' && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(k)) return
  if (e.target.tagName === 'BUTTON' && k === ' ') return
  const actions = { p: power, n: room, f: immersive, '?': help, Escape: back }
  if (state !== 'sleep')
    Object.assign(actions, {
      r: () => present('full'),
      b: bookmark,
      l: () => $('#library').click(),
      d: () => $('#settings').click(),
      m: () => goScreen(state === 'menu' ? 'page' : 'menu'),
      t: () => goScreen('contents'),
      Home: () => jump(0),
      End: () => jump(pages.length - 1),
    })
  if (state === 'page') {
    actions.ArrowLeft = actions.PageUp = () => turn(index - 1)
    actions.ArrowRight =
      actions.PageDown =
      actions[' '] =
        () => controls.find((a) => a.name === 'Next page').fn()
  } else if (state === 'menu' && slide !== null) {
    actions.ArrowLeft = () => preview(slide - 1)
    actions.ArrowRight = () => preview(slide + 1)
    if (e.target.tagName !== 'BUTTON') actions.Enter = () => jump(slide)
    actions.b = () => bookmark(slide)
  }
  if (Object.hasOwn(actions, k)) {
    e.preventDefault()
    if (!e.repeat || k.startsWith('Arrow')) actions[k]()
  }
})
document.addEventListener('visibilitychange', prepare)
async function init() {
  const active = load('active', 'crossing')
  const original = books.find((b) => b.id === (location.hash.slice(1) || active)) || builtIn
  const id = location.hash.slice(1)
  if (id) {
    try {
      history.replaceState(null, '', location.pathname + location.search)
    } catch {}
  }
  // Loading an imported title is asynchronous. Keep a usable first screen
  // even when browser storage has been disabled.
  openBook(original)
  try {
    const stored = await bookStore('getAll')
    for (const b of stored)
      if (
        typeof b.id === 'string' &&
        /^[a-f0-9]{64}$/.test(b.id) &&
        !books.some((x) => x.id === b.id)
      )
        books.push(b)
  } catch {}
  const b = books.find((x) => x.id === (id || active))
  if (b && b !== original && book === original && state === 'page' && kernel.stats(0) === 1)
    openBook(b)
  if (state === 'library') present()
  document.body.dataset.ready = 'true'
}
