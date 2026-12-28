const strategies = [
  'Render only on a miss. Previously read pages stay in the ring until replaced.',
  'Prepare the next page after every turn, even after a chapter jump.',
  'Prepare one page in the direction you just moved. Pause after a jump.',
  'Fill an equal number of pages on both sides of your current position.',
  'Build a longer lead as you keep turning in one direction.',
  'Prepare one page along your reading direction. Pause after repeated jumps.',
]
function measureLabel(ms) {
  return ms < 0.1 ? '&lt;0.1 ms' : ms.toFixed(1) + ' ms'
}
function inspect() {
  const slots = $('#slots')
  slots.style.setProperty('--n', pref.slots > 11 ? 7 : pref.slots > 7 ? 6 : Math.max(pref.slots, 5))
  slots.innerHTML = ''
  let filled = 0
  for (let i = 0; i < pref.slots; i++) {
    const val = kernel.resident(i),
      p = val & 0x7fffffff,
      spec = val < 0
    const b = document.createElement('button')
    b.className = 'slot ' + (!p ? 'empty' : p === index + 1 ? 'now' : 'ready')
    b.title = 'Buffer ' + i + ' · ' + (p ? 'Page ' + p + (spec ? ' · pre-rendered' : '') : 'Empty')
    b.setAttribute('aria-label', b.title)
    b.disabled = !p || p === index + 1
    if (p) {
      b.textContent = p
      filled++
      if (p > 99) b.style.fontSize = '10px'
      b.onclick = () => go(p - 1)
    }
    slots.append(b)
  }
  const count = kernel.stats(0),
    hits = kernel.stats(1)
  $('#hitRate').textContent = Math.round((100 * hits) / count) + '%'
  $('#renders').textContent = kernel.stats(2)
  $('#unused').textContent = kernel.stats(5)
  $('#unused').title = 'Predictions evicted before use'
  $('#cacheMessage').textContent =
    filled + ' of ' + pref.slots + ' buffers filled · ' + kernel.stats(6) + ' prefetched'
  $('#result').className = 'badge ' + (last.hit ? '' : 'cold')
  $('#result').textContent = last.hit ? 'Cache hit' : 'Cache miss'
  $('#pipeline').innerHTML = [
    ['stack', 'Buffer lookup', measureLabel(last.lookup)],
    ['pen', 'Page rendering', last.hit ? 'Skipped' : measureLabel(last.render)],
    ['screen', 'Canvas submit', measureLabel(last.submit)],
  ]
    .map(([ic, text, t]) => '<div class="step">' + icon(ic) + text + '<b>' + t + '</b></div>')
    .join('')
  $('#strategy').textContent = strategies[pref.mode]
  $('#footprint').textContent =
    'Browser buffer estimate · ' + ((filled * 1000 * 1370 * 4) / 1048576).toFixed(1) + ' MiB RGBA'
}
let idleId
const idle = window.requestIdleCallback?.bind(window) ?? ((f) => setTimeout(f, 16))
const stopIdle = window.cancelIdleCallback?.bind(window) ?? clearTimeout
function prepareNext(ticket) {
  stopIdle(idleId)
  if (ticket !== requestVersion || currentView !== 'reader' || document.hidden || !kernel.candidate())
    return
  idleId = idle(() => {
    if (ticket !== requestVersion || currentView !== 'reader' || document.hidden) return
    const p = kernel.candidate()
    if (!p) return
    const s = kernel.prefetch()
    drawPage(p - 1, s)
    inspect()
    prepareNext(ticket)
  })
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) prepareNext(requestVersion)
})
function markState() {
  const marked = record().marks.some((pos) => pageFor(pos) === index)
  $('#bookmark').setAttribute('aria-pressed', String(marked))
  $('#bookmark').title = marked ? 'Remove bookmark' : 'Bookmark page'
}
function go(target, initial = false) {
  if (
    !Number.isInteger(target) ||
    target < 0 ||
    target >= pages.length ||
    (!initial && target === index)
  )
    return
  track()
  stopIdle(idleId)
  requestVersion++
  index = target
  const t = performance.now(),
    val = kernel.turn(index + 1),
    slot = val & 255,
    hit = !!(val & 256),
    u = performance.now()
  if (!hit) drawPage(index, slot)
  const v = performance.now()
  $('#sheet').getContext('2d', { alpha: false }).drawImage(buffers[slot], 0, 0)
  last = { hit, slot, lookup: u - t, render: v - u, submit: performance.now() - v }
  $('#spoken').textContent = book.fixture
    ? 'Synthetic bitmap page ' + (index + 1)
    : chapterName(index) + ' ' + pages[index].lines.map((l) => l.line).join(' ')
  $('#prev').disabled = index === 0
  $('#next').disabled = index === pages.length - 1
  $('#seek').max = pages.length
  $('#seek').value = index + 1
  $('#seek').style.setProperty('--v', (100 * index) / Math.max(1, pages.length - 1) + '%')
  $('#position').textContent = 'Page ' + (index + 1) + ' of ' + pages.length
  $('#percent').textContent = Math.round((100 * (index + 1)) / pages.length) + '%'
  $('#booktitle').textContent = book.title
  if (!initial) {
    if (pref.tracking) {
      record().turns++
      const day = (days[dateKey()] ??= { seconds: 0, turns: 0 })
      day.turns++
    }
    record().pos = pages[index].pos
  }
  record().pct = Math.round((100 * (index + 1)) / pages.length)
  markState()
  inspect()
  if (!$('#reading').hidden) readingStats()
  persist()
  prepareNext(requestVersion)
}
function resetCache() {
  ++requestVersion
  stopIdle(idleId)
  buffers.forEach((c) => {
    if (c) {
      c.width = 1
      c.height = 1
    }
  })
  buffers = []
  kernel.reset(pref.slots, pref.mode, pages.length)
  $('#policy').value = pref.mode
  $('#capacity').value = pref.slots
  go(pageFor(record().pos), true)
}
function layout() {
  document.body.classList.toggle('night', pref.theme === 'night' && !book.fixture)
  $('#find').disabled = !!book.fixture
  paginate()
  resetCache()
}
function openBook(b) {
  track()
  book = b
  record()
  store('active', b.id)
  view('reader')
  layout()
  document.title = b.title + ' · Zero'
}
function view(id) {
  track()
  currentView = id
  document.body.classList.remove('focus', 'openInfo')
  all('.view').forEach((v) => (v.hidden = v.id !== id))
  all('[data-view]').forEach((b) => {
    b.classList.toggle('selected', b.dataset.view === id)
    if (b.dataset.view === id) b.setAttribute('aria-current', 'page')
    else b.removeAttribute('aria-current')
  })
  if (id === 'lab') graphs()
  if (id === 'library') library()
  if (id === 'reader' && pages.length) prepareNext(requestVersion)
  window.scrollTo(0, 0)
}
all('[data-view]').forEach((b) => (b.onclick = () => view(b.dataset.view)))
$('#capacity').onchange = (e) => {
  pref.slots = Number(e.target.value)
  resetCache()
}
$('#policy').onchange = (e) => {
  pref.mode = Number(e.target.value)
  resetCache()
}
$('#reset').onclick = () => {
  resetCache()
  toast('Cache cleared and current page rendered')
}
$('#prev').onclick = () => go(index - 1)
$('#next').onclick = () => go(index + 1)
$('#seek').oninput = (e) => {
  $('#position').textContent = 'Page ' + e.target.value + ' of ' + pages.length
  e.target.style.setProperty('--v', (100 * (e.target.value - 1)) / Math.max(1, pages.length - 1) + '%')
}
$('#seek').onchange = (e) => go(e.target.valueAsNumber - 1)
$('#position').onclick = () => {
  show(
    'Jump to page',
    '<form id="jump" class="row"><input aria-label="Page number" type="number" required min="1" max="' +
      pages.length +
      '" value="' +
      (index + 1) +
      '"> of ' +
      pages.length +
      ' <button class="primary">Go</button></form>',
  )
  $('#jump input').select()
  $('#jump').onsubmit = (e) => {
    e.preventDefault()
    go($('#jump input').valueAsNumber - 1)
    dlg.close()
  }
}
let startX, startY
$('#page').onpointerdown = (e) => {
  startX = e.clientX
  startY = e.clientY
}
$('#page').onpointerup = (e) => {
  if (e.button !== 0 || startX === undefined || Math.abs(e.clientY - startY) > 55) return
  const r = e.currentTarget.getBoundingClientRect()
  const left =
    Math.abs(e.clientX - startX) > 36 ? e.clientX > startX : e.clientX - r.left < r.width * 0.34
  startX = undefined
  go(index + (left ? -1 : 1))
}
$('#focus').onclick = () => document.body.classList.toggle('focus')
$('#mobileInfo').onclick = () => document.body.classList.add('openInfo')
$('#closeInfo').onclick = () => document.body.classList.remove('openInfo')
$('#bookmark').onclick = () => {
  const r = record(),
    before = r.marks.length
  r.marks = r.marks.filter((pos) => pageFor(pos) !== index)
  if (before === r.marks.length) {
    r.marks.push(pages[index].pos)
    toast('Bookmarked page ' + (index + 1))
  } else toast('Bookmark removed')
  markState()
  persist()
  if (!$('#reading').hidden) readingStats()
}
$('#page').onpointercancel = () => {
  startX = undefined
}
document.addEventListener('keydown', (e) => {
  if (dlg.open || currentView !== 'reader' || e.metaKey || e.ctrlKey || e.altKey) return
  if (e.key === 'Escape') {
    document.body.classList.remove('focus', 'openInfo')
    return
  }
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return
  if (e.key === ' ' && e.target.closest('button')) return
  const actions = {
    ArrowLeft: () => go(index - 1),
    ArrowRight: () => go(index + 1),
    PageUp: () => go(index - 1),
    PageDown: () => go(index + 1),
    ' ': () => go(index + 1),
    Home: () => go(0),
    End: () => go(pages.length - 1),
    m: () => mapPage(),
    '/': () => findText(),
    f: () => $('#focus').click(),
    b: () => $('#bookmark').click(),
    t: () => $('#toc').click(),
  }
  if (Object.hasOwn(actions, e.key)) {
    e.preventDefault()
    actions[e.key]()
  }
})
$('#style').onclick = () => {
  if (book.fixture) {
    show(
      'ARM test pages',
      '<p>The Rust fixture uses the exact 1-bit bitmap renderer from the benchmark. Font and page dimensions are fixed so pixel comparisons stay meaningful.</p>',
    )
    return
  }
  show(
    'Page settings',
    '<h3>Text size</h3><div id="sizes" class="seg"></div><h3>Typeface</h3><div id="fonts" class="seg"></div><h3>Paper</h3><div id="themes" class="seg"></div><p>Changes keep your place and rebuild the page cache.</p>',
  )
  for (const [id, key, choices] of [
    [
      'sizes',
      'size',
      [
        [30, 'XS'],
        [33, 'S'],
        [36, 'M'],
        [40, 'L'],
        [45, 'XL'],
        [51, 'XXL'],
      ],
    ],
    [
      'fonts',
      'font',
      [
        ['Georgia', 'Georgia'],
        ['Palatino', 'Palatino'],
        ['Arial', 'Sans'],
      ],
    ],
    [
      'themes',
      'theme',
      [
        ['paper', 'Ivory'],
        ['warm', 'Sepia'],
        ['night', 'Night'],
      ],
    ],
  ]) {
    for (const [val, label] of choices) {
      const b = document.createElement('button')
      b.textContent = label
      b.classList.toggle('on', pref[key] === val)
      b.onclick = () => {
        if (pref[key] === val) return
        pref[key] = val
        layout()
        $('#style').click()
      }
      $('#' + id).append(b)
    }
  }
}
function contents(saved = false) {
  show(
    book.title,
    '<div class="seg"><button id="chapters" class="' +
      (saved ? '' : 'on') +
      '">Chapters</button><button id="saved" class="' +
      (saved ? 'on' : '') +
      '">Bookmarks · ' +
      record().marks.length +
      '</button></div>',
  )
  $('#chapters').onclick = () => contents(false)
  $('#saved').onclick = () => contents(true)
  const refs = saved
    ? record()
        .marks.map(pageFor)
        .sort((a, b) => a - b)
    : sectionStarts
  if (!refs.length)
    modal.insertAdjacentHTML('beforeend', '<p>Press B or tap the bookmark icon to save a passage.</p>')
  for (const p of refs) {
    const b = document.createElement('button')
    b.className = 'tocItem'
    b.classList.toggle('active', saved ? p === index : pages[p].chapter === pages[index].chapter)
    b.innerHTML = esc(chapterName(p)) + '<span>' + String(p + 1) + '</span>'
    b.onclick = () => {
      dlg.close()
      go(p)
      document.body.classList.remove('openInfo')
    }
    modal.append(b)
  }
}
$('#toc').onclick = () => contents()
$('#trace').onclick = () => {
  const p = index + 1,
    s = last.slot
  show(
    'Trace the handoff',
    '<p>Page ' +
      p +
      ' maps to buffer ' +
      s +
      '. The Rust cache divides the page number by ' +
      pref.slots +
      ' and uses the remainder.</p><code>' +
      p +
      ' % ' +
      pref.slots +
      ' = ' +
      s +
      '     ' +
      (last.hit ? 'HIT · reused pixels' : 'MISS · drew a new page') +
      '</code><h3>What ARM would send</h3><p>In the packed QEMU test, bit 7 indicates one-bit pixels. The remaining bits identify the slot. The service number stays zero in both directions.</p><code>MOV X0, #' +
      (128 + s) +
      '    // slot ' +
      s +
      ' + 128\nSVC #0          // reader → display\n\nX0 ← checksum\nSVC #0          // display → reader</code><p>This is an explanation of the guest protocol. This browser runs the same Rust cache in WebAssembly and submits the image to a canvas. It does not execute ARM instructions.</p><button id="compare" class="primary">See ARM benchmarks ' +
      icon('arrow') +
      '</button>',
  )
  $('#compare').onclick = () => {
    dlg.close()
    view('lab')
  }
}
function duration(s) {
  return s >= 3600
    ? Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm'
    : s >= 60
      ? Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's'
      : Math.floor(s) + 's'
}
function readingStats() {
  const r = record(),
    week = Array.from({ length: 7 }, (_, i) => {
      const d = new Date()
      d.setDate(d.getDate() - 6 + i)
      return { label: d.toLocaleString('en', { weekday: 'short' }), ...days[dateKey(d)] }
    })
  const most = Math.max(1, ...week.map((d) => d.turns || 0))
  $('#reading').innerHTML =
    '<div class="block"><h3>This book</h3><div class="meters"><div><label>Reading</label><strong>' +
    duration(r.seconds) +
    '</strong></div><div><label>Turns</label><strong>' +
    r.turns +
    '</strong></div><div><label>Position</label><strong>' +
    r.pct +
    '%</strong></div></div><button class="detail" id="marks">' +
    icon('bookmark') +
    'Bookmarks · ' +
    r.marks.length +
    '</button></div><div class="block"><h3>Seven days of reading</h3><p class="caption">Page turns across all books</p><div class="week">' +
    week
      .map(
        (d) =>
          '<div><span>' +
          (d.turns || 0) +
          '</span><b style="height:' +
          Math.max(2, (94 * (d.turns || 0)) / most) +
          'px"></b>' +
          d.label +
          '</div>',
      )
      .join('') +
    '</div></div><div class="block"><p class="caption">Stored only in this browser. Reading time counts visible intervals up to three minutes between actions. Reopen this panel to refresh.</p><button class="detail" id="exportStats">' +
    icon('save') +
    'Export daily stats</button><br><button class="small" id="clearStats">Reset statistics</button></div>'
  $('#reading').insertAdjacentHTML(
    'beforeend',
    '<div class="row controls"><label for="tracking">Track reading time and turns</label><input id="tracking" type="checkbox" ' +
      (pref.tracking ? 'checked' : '') +
      '></div><p class="caption">Positions and bookmarks are saved separately.</p>',
  )
  $('#tracking').onchange = (e) => {
    track()
    pref.tracking = e.target.checked
    persist()
    readingStats()
  }
  $('#marks').onclick = () => contents(true)
  $('#exportStats').onclick = () =>
    download(
      'reading-stats.csv',
      'date,seconds,turns\n' +
        Object.entries(days)
          .map(([day, v]) => [day, Math.round(v.seconds), v.turns].join(','))
          .join('\n'),
      'text/csv',
    )
  $('#clearStats').onclick = () => {
    if (confirm('Reset all reading time and turn counts? Positions and bookmarks stay.')) {
      days = {}
      Object.values(records).forEach((v) => (v.seconds = v.turns = 0))
      liveTime = performance.now()
      persist()
      readingStats()
    }
  }
}
all('[data-tab]').forEach(
  (b) =>
    (b.onclick = () => {
      track()
      all('[data-tab]').forEach((t) => {
        const selected = t === b
        t.classList.toggle('on', selected)
        $('#' + t.dataset.tab).hidden = !selected
      })
      if (b.dataset.tab === 'reading') readingStats()
    }),
)
