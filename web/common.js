const $ = (s) => document.querySelector(s),
  all = (s) => [...document.querySelectorAll(s)]
const icons = {
  light:
    'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 2.8q-1 .4-1 2.2M12 17h.01',
  find: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  map: 'M3 4h7v7H3zM14 4h7v7h-7zM3 15h7v6H3zM14 15h7v6h-7z',
  book: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5Q17 3 12 6v14',
  books: 'M4 4v16M8 4v16M12 5l2 15M16 4l5 15',
  chart: 'M3 3v18h18M7 16v-5m6 5V5m6 11V8',
  wifi: 'M2 8q10-8 20 0M5.5 12q6.5-5 13 0M9 16q3-2.5 6 0M12 20h.1',
  plus: 'M12 4v16M4 12h16',
  list: 'M4 6h.1M4 12h.1M4 18h.1M9 6h12M9 12h12M9 18h12',
  down: 'M6 9l6 6 6-6',
  bookmark: 'M5 4q0-2 2-2h10q2 0 2 2v18l-7-5-7 5z',
  expand: 'M3 9V3h6M15 3h6v6M3 15v6h6M15 21h6v-6',
  activity: 'M2 12h5l3-9 4 18 3-9h5',
  right: 'M9 5l7 7-7 7',
  left: 'M15 5l-7 7 7 7',
  x: 'M5 5l14 14M5 19L19 5',
  reset: 'M3 10a9 9 0 1 1 2 8M3 4v6h6',
  terminal: 'M3 6l6 6-6 6M12 18h8',
  chip: 'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3',
  stack: 'M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5',
  eye: 'M2 12Q12-3 22 12 12 27 2 12M9 12a3 3 0 1 1 6 0 3 3 0 1 1-6 0',
  screen: 'M3 3h18v14H3zM12 17v4M8 21h8',
  save: 'M12 2v13l5-5m-5 5-5-5M3 16v5h18v-5',
  pen: 'M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  star: 'M12 2l2 8 8 2-8 2-2 8-2-8-8-2 8-2z',
  moon: 'M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11',
}
const icon = (name) =>
  '<i><svg width="19" height="19" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  icons[name] +
  '"/></svg></i>'
all('[data-i]').forEach((el) => (el.outerHTML = icon(el.dataset.i)))
const esc = (s) =>
  String(s).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
// The simulator and inspection reader can run side by side without clobbering
// each other's progress, themes or statistics in browsers sharing file origins.
const isSimulator = document.body.hasAttribute('data-simulator')
const storageKey = isSimulator ? 'inklab-sim1.' : 'inklab2.'
function store(k, v) {
  try {
    localStorage.setItem(storageKey + k, JSON.stringify(v))
    return true
  } catch {
    return false
  }
}
function load(k, d) {
  try {
    return JSON.parse(localStorage.getItem(storageKey + k)) ?? d
  } catch {
    return d
  }
}
function download(name, data, type = 'text/plain;charset=utf-8') {
  const a = document.createElement('a'),
    url = URL.createObjectURL(new Blob([data], { type }))
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}
const dlg = $('#dialog'),
  modal = $('#modal')
function show(title, body) {
  $('#dialogTitle').textContent = title
  modal.innerHTML = body
  if (!dlg.open) dlg.showModal()
  dlg.scrollTop = 0
}
$('#dismiss').onclick = () => dlg.close()
dlg.addEventListener('click', (e) => {
  if (e.target === dlg) {
    const r = dlg.getBoundingClientRect()
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      dlg.close()
  }
})
let notice
function toast(msg) {
  clearTimeout(notice)
  $('#toast').textContent = msg
  $('#toast').hidden = false
  notice = setTimeout(() => ($('#toast').hidden = true), 3600)
}
function dateKey(d = new Date()) {
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].join('-')
}
function choices(key, options) {
  const saved = load(key, {})
  const clean = {}
  for (const [name, allowed] of Object.entries(options))
    clean[name] = allowed.includes(saved[name]) ? saved[name] : allowed[0]
  return clean
}
let pref = choices('prefs', {
  size: [36, 30, 33, 40, 45, 51],
  font: ['Georgia', 'Palatino', 'Arial'],
  theme: ['paper', 'warm', 'night'],
  mode: [5, 0, 1, 2, 3, 4],
  slots: [7, 3, 5, 11, 21],
  tracking: [true, false],
})
const themes = {
  paper: ['#fffdf6', '#1b2724'],
  warm: ['#f9edcf', '#3c2b19'],
  night: ['#182621', '#e7e7d8'],
}
const kernel = new WebAssembly.Instance(
  new WebAssembly.Module(Uint8Array.from(atob(binary), (c) => c.charCodeAt(0))),
).exports
const books = [builtIn, fixtureBook]
let book = builtIn,
  index = 0,
  pages = [],
  sectionStarts = [],
  buffers = [],
  requestVersion = 0
const offset = (n) => Number.isSafeInteger(n) && n >= 0
function activity(key) {
  const rows = {}
  for (const [id, v] of Object.entries(load(key, {}))) {
    if (!v || typeof v !== 'object') continue
    const counters = {
      turns: offset(v.turns) ? v.turns : 0,
      seconds: Number.isFinite(v.seconds) && v.seconds > 0 ? v.seconds : 0,
    }
    if (key === 'days') {
      if (/^\d{4}-\d{1,2}-\d{1,2}$/.test(id)) rows[id] = counters
    } else if (/^(?:crossing|plates|fixture|[a-f0-9]{64})$/.test(id)) {
      rows[id] = {
        ...counters,
        pos: offset(v.pos) ? v.pos : 0,
        pct: offset(v.pct) && v.pct <= 100 ? v.pct : 0,
        marks: Array.isArray(v.marks) ? v.marks.filter(offset) : [],
      }
    }
  }
  return rows
}
let records = activity('records'),
  days = activity('days'),
  liveTime = 0,
  currentView = 'reader',
  last
function record() {
  return (records[book.id] ??= { pos: 0, pct: 0, marks: [], turns: 0, seconds: 0 })
}
// Merge this tab's changes with the last saved state. Closing an older tab
// should not rewind a newer position or discard its bookmarks.
function saveRows(key, local, snapshot) {
  const remote = activity(key)
  for (const id of Object.keys(snapshot)) if (!Object.hasOwn(local, id)) delete remote[id]
  for (const [id, v] of Object.entries(local)) {
    const base = snapshot[id]
    if (!base) {
      remote[id] = v
      continue
    }
    const dest = remote[id]
    if (!dest) continue
    for (const name of ['turns', 'seconds']) {
      const delta = v[name] - base[name]
      if (delta !== 0) dest[name] = delta < 0 ? v[name] : dest[name] + delta
    }
    if (key !== 'records') continue
    if (v.pos !== base.pos || v.pct !== base.pct) {
      dest.pos = v.pos
      dest.pct = v.pct
    }
    const oldMarks = new Set(base.marks),
      marks = new Set(v.marks)
    const result = new Set(dest.marks)
    for (const n of oldMarks) if (!marks.has(n)) result.delete(n)
    for (const n of marks) if (!oldMarks.has(n)) result.add(n)
    v.marks = dest.marks = [...result]
  }
  if (store(key, remote)) return JSON.parse(JSON.stringify(local))
  return snapshot
}
let savedRecords = JSON.parse(JSON.stringify(records)),
  savedDays = JSON.parse(JSON.stringify(days))
let savedPrefs = JSON.stringify(pref)
function persist() {
  savedRecords = saveRows('records', records, savedRecords)
  savedDays = saveRows('days', days, savedDays)
  if (JSON.stringify(pref) !== savedPrefs && store('prefs', pref)) savedPrefs = JSON.stringify(pref)
}
function track() {
  const now = performance.now()
  if (liveTime && currentView === 'reader' && pref.tracking) {
    const dt = Math.min(180, (now - liveTime) / 1000)
    record().seconds += dt
    const day = (days[dateKey()] ??= { seconds: 0, turns: 0 })
    day.seconds += dt
  }
  liveTime = document.hidden ? 0 : now
}
document.addEventListener('visibilitychange', () => {
  track()
  persist()
})
window.addEventListener('pagehide', () => {
  track()
  persist()
})
function paperCanvas(w = 1000, h = 1370) {
  const cv = document.createElement('canvas')
  cv.width = w
  cv.height = h
  return cv
}
const measure = paperCanvas().getContext('2d')
const bodyFont = () => pref.size + 'px ' + pref.font + ', serif'
const chapterName = (i) => book.chapters[pages[i].chapter].title
function paginate() {
  pages = []
  sectionStarts = []
  if (book.fixture) {
    sectionStarts.push(0)
    pages = Array.from({ length: 1024 }, (_, i) => ({ pos: i, chapter: 0, lines: [] }))
    return
  }
  measure.font = bodyFont()
  const space = measure.measureText(' ').width,
    lh = Math.round(pref.size * 1.48)
  const widths = new Map()
  function measureWord(word) {
    const cached = widths.get(word)
    if (cached !== undefined) return cached
    const w = measure.measureText(word).width
    if (widths.size < 8192) widths.set(word, w)
    return w
  }
  let base = 0
  book.chapters.forEach(({ title, text }, chapter) => {
    sectionStarts.push(pages.length)
    let page, y
    function start(pos, first) {
      page = { chapter, first, pos, lines: [] }
      pages.push(page)
      y = first ? (book.id === 'crossing' ? 640 : 296) : 155
    }
    start(base, true)
    for (const para of text.matchAll(/[^\r\n]+/gu)) {
      let line = '',
        width = 0,
        offset = 0
      function flush() {
        if (!line) return
        if (y > 1246) start(offset, false)
        page.lines.push({ line, y, pos: offset })
        line = ''
        width = 0
        y += lh
      }
      for (const token of para[0].matchAll(/\S+/gu)) {
        const word = token[0],
          pos = base + para.index + token.index
        const w = measureWord(word)
        if (line && width + space + w > 820) flush()
        if (w > 820) {
          let cursor = pos
          for (const ch of word) {
            let cw = measure.measureText(ch).width
            if (width + cw > 820) flush()
            if (!line) offset = cursor
            line += ch
            width += cw
            cursor += ch.length
          }
        } else {
          if (!line) offset = pos
          if (line) {
            line += ' '
            width += space
          }
          line += word
          width += w
        }
      }
      flush()
      y += Math.floor(lh * 0.39)
    }
    base += text.length + 1
  })
}
function pageFor(pos) {
  let l = 0,
    h = pages.length
  while (l + 1 < h) {
    const m = (l + h) >> 1
    if (pages[m].pos <= pos) l = m
    else h = m
  }
  return l
}
function clipped(c, text, width) {
  let s = text.slice(0, 180)
  if (c.measureText(s).width <= width) return s
  while (s.length && c.measureText(s + '…').width > width) s = s.slice(0, -1)
  return s + '…'
}
function drawPage(i, slot, native = false) {
  const cv = (buffers[slot] ??= native ? paperCanvas(1264, 1680) : paperCanvas())
  const c = cv.getContext('2d', { alpha: false })
  if (book.fixture) {
    const ptr = kernel.fixture(i + 1)
    const bits = new Uint8Array(kernel.memory.buffer, ptr, 265440)
    const full = native ? cv : paperCanvas(1264, 1680),
      fc = full.getContext('2d')
    const img = fc.createImageData(1264, 1680),
      pix = new Uint32Array(img.data.buffer)
    for (let j = 0; j < pix.length; j++)
      pix[j] = bits[j >> 3] & (128 >> (j % 8)) ? 0xffffffff : 0xff000000
    fc.putImageData(img, 0, 0)
    if (native) return
    c.fillStyle = 'white'
    c.fillRect(0, 0, 1000, 1370)
    c.drawImage(full, 0, 20, 1000, 1329)
    return
  }
  if (native) c.setTransform(1264 / 1000, 0, 0, 1680 / 1370, 0, 0)
  const p = pages[i],
    name = chapterName(i),
    [paper, ink] = themes[native ? 'paper' : pref.theme]
  c.fillStyle = paper
  c.fillRect(0, 0, 1000, 1370)
  c.fillStyle = ink
  c.textAlign = 'center'
  if (p.first) {
    let y = 99
    if (book.id === 'crossing') {
      c.save()
      c.translate(80, 53)
      engraving(c, p.chapter + 1, ink, paper)
      c.restore()
      y = 453
    }
    c.fillStyle = ink
    c.font = '500 21px -apple-system, sans-serif'
    c.letterSpacing = '5px'
    c.fillText('CHAPTER ' + String(p.chapter + 1).padStart(2, '0'), 500, y)
    c.letterSpacing = '-2px'
    let fs = 86
    do {
      c.font = fs + 'px Georgia, serif'
      fs -= 2
    } while (fs > 43 && c.measureText(name).width > 834)
    c.fillText(clipped(c, name, 840), 500, y + 97)
  } else {
    c.letterSpacing = '3px'
    c.font = '21px -apple-system, sans-serif'
    c.globalAlpha = 0.7
    c.fillText(clipped(c, name.toUpperCase(), 830), 500, 65)
    c.globalAlpha = 1
  }
  c.letterSpacing = '0px'
  c.font = bodyFont()
  c.textAlign = 'left'
  for (const { line, y } of p.lines) c.fillText(line, 90, y, 820)
  c.font = '25px Georgia,serif'
  c.textAlign = 'center'
  c.fillText(String(i + 1), 500, 1313)
}
