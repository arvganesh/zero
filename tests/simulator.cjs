// Browser-free simulator regression checks. Run after build.py with @napi-rs/canvas.
'use strict'
const assert = require('node:assert/strict')
const vm = require('node:vm')
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { createCanvas, Path2D } = require('@napi-rs/canvas')
const html = readFileSync(join(__dirname, '..', 'Zero-Simulator.html'), 'utf8')
const script = new vm.Script(html.match(/<script>([\s\S]*?)<\/script>/)[1], {
  filename: 'Zero-Simulator.html',
})
const prefix = 'inklab-sim1.'
async function boot(data = new Map(), hash = '') {
  const elements = new Map()
  function element(tagName = 'DIV') {
    const attrs = new Map(),
      classes = new Set(),
      listeners = new Map()
    return {
      style: {},
      dataset: {},
      tagName,
      children: [],
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k),
      hasAttribute: (k) => attrs.has(k),
      setPointerCapture() {},
      classList: {
        contains: (k) => classes.has(k),
        toggle(k, on = !classes.has(k)) {
          if (on) classes.add(k)
          else classes.delete(k)
          return on
        },
      },
      append(child) {
        this.children.push(child)
      },
      replaceChildren(fragment) {
        this.children = fragment.children
      },
      contains(child) {
        return this.children.includes(child)
      },
      focus() {
        document.activeElement = this
      },
      showModal() {
        this.open = true
      },
      close() {
        this.open = false
      },
      click() {
        if (!this.disabled) this.onclick?.({ detail: 0 })
      },
      addEventListener(k, f) {
        if (!listeners.has(k)) listeners.set(k, [])
        listeners.get(k).push(f)
      },
      fire(k, e) {
        for (const fn of listeners.get(k) || []) fn(e)
      },
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 1264, height: 1680, bottom: 1680 }),
    }
  }
  const get = (k) => {
    if (!elements.has(k)) elements.set(k, element())
    return elements.get(k)
  }
  elements.set('#screen', Object.assign(createCanvas(1264, 1680), { dataset: {} }))
  const document = Object.assign(element(), {
    body: element('BODY'),
    hidden: false,
    querySelector: get,
    querySelectorAll: () => [],
    createElement: (k) => (k === 'canvas' ? createCanvas(1, 1) : element(k.toUpperCase())),
    createDocumentFragment: () => element(),
  })
  document.body.setAttribute('data-simulator', '')
  document.activeElement = document.body
  const location = { hash, pathname: '/Zero-Simulator.html', search: '' }
  const window = element()
  const ctx = vm.createContext({
    window,
    document,
    location,
    history: {
      replaceState() {
        location.hash = ''
      },
    },
    localStorage: {
      getItem: (k) => data.get(k) ?? null,
      setItem: (k, v) => data.set(k, v),
    },
    Path2D,
    TextDecoder,
    TextEncoder,
    atob,
    performance,
    console,
    matchMedia: () => ({ matches: true }),
    // Reduced motion makes all screen writes synchronous. Defer all speculation.
    setTimeout() {
      return 1
    },
    clearTimeout() {},
  })
  await script.runInContext(ctx)
  assert.equal(document.body.dataset.ready, 'true')
  const run = (s) => vm.runInContext(s, ctx)
  const key = (key) => document.fire('keydown', { key, target: document.body, preventDefault() {} })
  const point = (kind, x, y) =>
    get('#glass')['onpointer' + kind]({
      isPrimary: true,
      button: 0,
      pointerId: 1,
      clientX: x,
      clientY: y,
      preventDefault() {},
    })
  const touch = (x, y, u = x, v = y) => {
    point('down', x, y)
    point('up', u, v)
  }
  const click = (name) => {
    const btn = get('#touch').children.find((el) => el.getAttribute('aria-label') === name)
    assert.ok(btn, 'Missing touch target ' + name)
    btn.click()
  }
  return { run, key, point, touch, click, get, window, location }
}

async function test() {
  const data = new Map([
    [prefix + 'prefs', '{"slots":2,"theme":"unknown"}'],
    [prefix + 'records', '{"crossing":{"pos":0,"marks":null}}'],
    [prefix + 'lamp', '{"ghost":9}'],
    [prefix + 'days', 'bad JSON'],
  ])
  const a = await boot(data)
  const { key, run, point, touch, click, get } = a
  assert.equal(run('pref.slots===7 && pref.theme==="paper" && lamp.ghost===1'), true)
  assert.equal(run('index===0 && state==="page" && record().marks.length===0'), true)
  key('ArrowLeft')
  assert.equal(run('index'), 0)
  touch(930, 700)
  assert.equal(run('index'), 1)
  touch(960, 700, 100, 700)
  assert.equal(run('index'), 2)
  touch(150, 700, 970, 700)
  assert.equal(run('index'), 1)
  key('b')
  assert.ok(run('marked()'))
  const saved = run('record().pos')
  // An ordinary vertical drag through text should not open either edge menu.
  touch(620, 740, 615, 1250)
  touch(625, 920, 620, 400)
  assert.equal(run('state'), 'page')
  touch(630, 60, 621, 520)
  assert.equal(run('state'), 'display')
  key('Escape')
  const snapshot = () => run(`JSON.stringify([
    index,record().pos,record().pct,record().turns,record().marks,last.slot,
    Array.from({length:7},(_,i)=>kernel.stats(i)),
    Array.from({length:pref.slots},(_,i)=>kernel.resident(i))
  ])`)
  const before = snapshot()
  touch(600, 1600, 602, 985)
  assert.ok(run('state==="menu" && slide===index && previewIndex===-1'))
  click('Next preview')
  assert.equal(run('slide'), 2)
  touch(301, 680, 952, 690)
  assert.equal(run('slide'), 1)
  click('Next chapter')
  assert.ok(run('slide===sectionStarts[pages[index].chapter+1]'))
  point('down', 320, 1510)
  point('move', 935, 1510)
  point('up', 1169, 1510)
  assert.ok(run('slide===pages.length-1 && previewIndex===slide && buffers[pref.slots]'))
  assert.equal(snapshot(), before)
  click('Back to page 2')
  assert.ok(run('state==="page" && slide===null && buffers.length<=pref.slots'))
  assert.equal(snapshot(), before)
  touch(500, 70)
  assert.equal(run('state'), 'menu')
  point('down', 640, 1508)
  assert.ok(run('slide>0'))
  key('d')
  point('up', 640, 1508)
  key('d')
  assert.ok(run('state==="menu" && slide===null && down===null'))
  click('Display')
  touch(1020, 398)
  const brightness = run('lamp.brightness')
  assert.ok(brightness > 12 && brightness <= 24)
  click('Page turn Slow')
  click('Ghosting Strong')
  assert.ok(run('lamp.speed===290 && lamp.ghost===2'))
  key('p')
  assert.ok(run('state==="sleep"'))
  assert.equal(get('#settings').disabled, true)
  key('ArrowRight')
  touch(900, 800)
  key('l')
  assert.ok(run('state==="sleep" && index===1'))
  key('p')
  assert.equal(run('state'), 'display')
  key('Escape')
  click('Contents')
  click('Bookmarks')
  assert.equal(run('state'), 'marks')
  key('Escape')
  click('Type')
  click('Size XXL')
  click('Done')
  assert.ok(run('state==="page" && marked() && pref.size===51'))
  assert.equal(run('record().pos'), saved)
  const b = await boot(data)
  assert.equal(b.run('record().pos'), saved)
  assert.equal(b.run('lamp.brightness'), brightness)
  assert.ok(b.run('marked() && lamp.speed===290 && pref.size===51'))
  key('ArrowRight')
  key('b')
  const latestMark = run('record().pos')
  b.key('ArrowRight')
  b.key('ArrowRight')
  const newest = b.run('record().pos')
  a.window.fire('pagehide', {})
  const merged = JSON.parse(data.get(prefix + 'records')).crossing
  assert.ok(merged.marks.includes(saved) && merged.marks.includes(latestMark))
  assert.equal(merged.pos, newest)
  key('End')
  key('ArrowRight')
  assert.equal(run('state'), 'end')
  click('Start again')
  assert.ok(run('index===0 && state==="page"'))
  const c = await boot(data, '#plates')
  assert.equal(c.location.hash, '')
  assert.ok(c.run('book.id==="plates" && pages.length===8'))
  // A preview must show actual pixels and commit exactly once, including test plates.
  c.key('m')
  c.touch(1170, 1510)
  assert.ok(c.run('slide===7 && index===0 && record().turns===0'))
  c.key('ArrowLeft')
  assert.equal(c.run('slide'), 6)
  c.click('Bookmark preview')
  assert.ok(c.run('marked(6) && !marked() && index===0 && record().turns===0'))
  c.key('b')
  assert.ok(c.run('!marked(6) && record().turns===0'))
  assert.ok(c.run('paint.getImageData(352,531,1,1).data[0] > 240'))
  assert.ok(c.run('paint.getImageData(456,531,1,1).data[0] < 32'))
  c.touch(630, 816)
  assert.ok(c.run('state==="page" && index===6 && record().turns===1 && slide===null'))
  c.key('m')
  c.point('down', 122, 1510)
  c.get('#glass').onpointercancel()
  assert.ok(c.run('slide===null && previewIndex===-1 && !buffers[pref.slots] && index===6'))
  c.key('Escape')
  c.touch(400, 1580, 400, 780)
  c.key('ArrowRight')
  c.key('Enter')
  assert.ok(c.run('index===7 && state==="page" && record().turns===2'))
  c.key('l')
  c.click('Read The Crossing')
  assert.equal(c.run('book.id'), 'crossing')
  const blocked = await boot({
    get() {
      throw Error('disabled')
    },
    set() {
      throw Error('disabled')
    },
  })
  blocked.key('ArrowRight')
  blocked.key('b')
  assert.ok(blocked.run('index===1 && marked()'))
  console.log(
    'PASS simulator: edge gestures, page previews, cache isolation, menus, interrupted seek, settings, sleep, reflow, reload, tab merge, end, plates, blocked storage',
  )
}
test().catch((err) => {
  console.error(err)
  process.exitCode = 1
})
