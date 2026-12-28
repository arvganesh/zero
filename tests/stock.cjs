// Run the exact single-file Kindle reader without Chrome or a network.
const assert = require('node:assert/strict')
const vm = require('node:vm')
const { readFileSync } = require('node:fs')
const { createHash } = require('node:crypto')
const { inflateSync } = require('node:zlib')
const html = readFileSync('Zero-Paperwhite.html', 'utf8')
const script = html.split('<script>')[1].split('</script>')[0]
assert.ok(html.includes("'sha256-" + createHash('sha256').update(script).digest('base64') + "'"))
assert.doesNotMatch(html, /https?:\/\/|WebAssembly|XMLHttpRequest|localStorage|fetch\(/)
assert.equal((html.match(/<h2 id="c\d+">/g) || []).length, 8)
assert.match(html,/#stage,#page,button\s*\{[^}]*-webkit-tap-highlight-color:transparent/)
assert.doesNotMatch(html, /\b(?:animation|transition)\s*:/)
const src = Array.from(script.matchAll(/"src":"([^"]+)"/g), m => m[1])
assert.equal(src.length,44)
assert.equal(new Set(src).size,44)
function pixels(uri) {
  assert.match(uri,/^data:image\/png;base64,/)
  const png = Buffer.from(uri.split(',')[1], 'base64')
  assert.equal(png.readUInt32BE(16),1264)
  assert.equal(png.readUInt32BE(20),1680)
  assert.equal(png[24],4)
  assert.equal(png[25],0)
  const rows = inflateSync(png.subarray(41,41+png.readUInt32BE(33)))
  assert.equal(rows.length,633*1680)
  for (let i = 0; i < rows.length; i += 633) assert.equal(rows[i],0)
  return rows
}
const raster = src.map(pixels)
// Each byte holds two gray levels. The zero filter byte stays zero.
const threshold = Uint8Array.from({length:256}, (_,v) => (v&128 ? 0xf0 : 0) | (v&8 ? 15 : 0))
for (let i = 0; i < 16; i++) {
  const expected = raster[i].map(v => threshold[v])
  assert.ok(expected.equals(raster[28+i]), 'B&W differs from thresholded story page '+(i+1))
}
function trial(images) {
  const frames = [], timers = new Map()
  let serial = 0
  const make = () => ({
    style:{}, children:[], clientWidth:1000,
    setAttribute(k,v){this[k]=v},
    appendChild(x){this.children.push(x)},
    replaceChild(x,old){assert.equal(old,els.page);els.page=x}
  })
  const els = Object.fromEntries(Array.from(html.matchAll(/ id="(\w+)"/g),m=>[m[1],make()]))
  const document = {body:make(), getElementById:id=>els[id],createElement:make}
  function Image() {
    this.complete = images !== 'delayed'
    this.naturalWidth = images === true ? 1264 : 0
    frames.push(this)
  }
  function setTimeout(fn, ms) {
    assert.equal(ms, 5000)
    timers.set(++serial, fn)
    return serial
  }
  function tick() {
    for (const [id,fn] of [...timers]) {
      timers.delete(id)
      fn()
    }
  }
  vm.runInNewContext(script,{document,Image,setTimeout,clearTimeout:id=>timers.delete(id)})
  return {els,document,frames,timers,tick}
}
const {els,document:doc}=trial(true)
assert.equal(doc.body.className,'ready')
assert.equal(els.page.src,src[0])
assert.ok(els.prev.disabled)
els.stage.onclick({clientX:920})
assert.equal(els.page.src,src[1])
els.stage.onclick({clientX:10})
assert.equal(els.page.src,src[0])
els.nav.onclick()
assert.equal(els.chapters.children.length,8)
els.chapters.children[1].onclick()
assert.equal(els.page.src,src[2])
els.plates.onclick()
assert.equal(els.page.src,src[16])
els.checker.onclick()
assert.equal(els.page.src,src[20])
els.next.onclick()
assert.equal(els.page.src,src[21])
els.bitmap.onclick()
for(let i=0;i<4;i++) {
  assert.equal(els.page.src,src[24+i])
  doc.onkeydown({keyCode:39})
}
assert.ok(els.next.disabled)
assert.ok(els.timed.disabled)
els.plain.onclick()
assert.equal(doc.body.className,'')
assert.equal(trial(false).els.text.style.display,'block')

const tone = trial(true).els
tone.next.onclick()
tone.nav.onclick()
assert.match(tone.tone.textContent,/black and white · Page 2/)
tone.tone.onclick()
assert.equal(tone.page.src,src[29])
assert.match(tone.nav.textContent,/B&W  2 \/ 16/)
tone.nav.onclick()
tone.chapters.children[1].onclick()
assert.equal(tone.page.src,src[30])
tone.nav.onclick()
tone.checker.onclick()
tone.nav.onclick()
assert.match(tone.tone.textContent,/grayscale · Page 3/)
tone.tone.onclick()
assert.equal(tone.page.src,src[2])
assert.equal(tone.menu.style.display,'none')

// A timed turn exercises exactly the same pair of pages as a tap.
const handsFree = trial(true)
const buttons = handsFree.els
buttons.nav.onclick()
buttons.timed.onclick()
assert.equal(buttons.menu.style.display,'none')
assert.equal(buttons.page.src,src[0])
assert.equal(handsFree.timers.size,1)
handsFree.tick()
handsFree.tick()
assert.equal(buttons.page.src,src[1])
buttons.nav.onclick()
buttons.timed.onclick()
buttons.prev.onclick()
handsFree.tick()
assert.equal(buttons.page.src,src[0])
buttons.nav.onclick()
buttons.timed.onclick()
buttons.nav.onclick()
handsFree.tick()
assert.equal(buttons.menu.style.display,'block')
assert.equal(buttons.page.src,src[0])

// Do not show an unloaded image or let an earlier turn win a race.
const slow = trial('delayed')
const s = slow.els
slow.frames[0].onload()
assert.equal(s.page.src,src[0])
s.next.onclick()
assert.equal(s.page.src,src[0])
assert.match(s.nav.textContent,/1 \/ 16/)
s.next.onclick()
slow.frames[2].onload()
assert.equal(s.page.src,src[2])
slow.frames[1].onload()
assert.equal(s.page.src,src[2])
assert.match(s.nav.textContent,/3 \/ 16/)
slow.frames[3].onerror()
assert.equal(slow.document.body.className,'ready')
s.next.onclick()
assert.equal(s.text.style.display,'block')
const canceled = trial('delayed')
canceled.frames[0].onload()
canceled.els.next.onclick()
canceled.els.nav.onclick()
canceled.frames[1].onload()
assert.equal(canceled.els.page.src,src[0])
assert.equal(canceled.els.menu.style.display,'block')
console.log('PASS stock reader. All 44 images, matched B&W stories, navigation, timed turns, delayed loads, fallback and CSP verified.')
