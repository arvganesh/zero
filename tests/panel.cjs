// Exercise the shipping optical model against the actual eight-plate artwork.
// No browser, application profile, USB device or display server is involved.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const { createCanvas } = require('@napi-rs/canvas')
const load = (name) => fs.readFileSync('web/' + name + '.js', 'utf8')
const screen = createCanvas(1264, 1680)
screen.dataset = {}
const glass = { style: {} }
const output = screen.getContext('2d')
const jobs = new Map()
let sequence = 0
let clock = 0
const callback = (f, delay) => {
  const id = ++sequence
  jobs.set(id, { f, delay })
  return id
}
const pending = () => {
  assert.equal(jobs.size, 1)
  return jobs.entries().next().value
}
const run = () => {
  const [id, { f, delay }] = pending()
  jobs.delete(id)
  clock += delay
  f()
  return delay
}
const init = Function(
  'paperCanvas',
  '$',
  'matchMedia',
  'setTimeout',
  'clearTimeout',
  'document',
  'performance',
  [load('book'), load('art'), load('plates'), load('panel')].join('\n') +
    `\nlet state="page", book={plates:true}, lamp={brightness:12,warmth:0,ghost:1,invert:false,interval:6,speed:135,motion:false};
  return {draw(n,mode){ drawPlate(paint,n);panel.draw(mode) }, lamp,light:panel.light, sleep(v){state=v?'sleep':'page';panel.light()} }`,
)
const motion = { matches: false }
let dark = false
const sim = init(
  createCanvas,
  (q) => (q === '#screen' ? screen : glass),
  () => motion,
  callback,
  (id) => jobs.delete(id),
  { body: { classList: { contains: () => dark } } },
  { now: () => clock },
)
const { draw, lamp } = sim
const pixel = (x, y) => output.getImageData(x, y, 1, 1).data[0]
const tones = () => Array.from({ length: 16 }, (_, i) => pixel(111 + 68 * i, 1475))
const samples = () => [pixel(222, 492), pixel(386, 492)]
draw(3, 'full')
const ramp = tones()
assert.equal(new Set(ramp).size, 16)
assert.deepEqual(
  ramp,
  Array.from({ length: 16 }, (_, i) => 25 + Math.round(i * 17 * 0.9)),
)
const retained = []
for (const strength of [0, 1, 2]) {
  lamp.ghost = strength
  draw(5, 'full')
  draw(6, 'page')
  const a = samples()
  assert(a[0] < a[1])
  retained.push(a[1] - a[0])
  draw(6, 'ui')
  assert.deepEqual(samples(), a)
  draw(7, 'full')
  draw(8, 'page')
  assert.deepEqual(samples(), a.reverse())
  draw(8, 'full')
  assert.deepEqual(samples(), [255, 255])
}
assert(retained[0] < retained[1] && retained[1] < retained[2])
console.log('Afterimage contrast on 8-bit scale', retained, 'and zero after full refresh')
for (let t = 1; t <= 12; t++) {
  draw(t % 2 ? 5 : 6, 'page')
  assert.equal(screen.dataset.refresh, t % 6 ? 'partial' : 'full')
}
lamp.motion = true
draw(5, 'page')
assert.equal(screen.dataset.phase, 'writing')
assert.equal(run(), 135)
draw(6, 'full')
assert.equal(screen.dataset.phase, 'invert')
run()
assert.equal(screen.dataset.phase, 'erase')
run()
assert.equal(screen.dataset.phase, 'settled')
assert.deepEqual(samples(), [255, 255])

// Reverse a partial turn before its deadline. The untouched white stays white.
lamp.ghost = 2
draw(5, 'page')
assert.deepEqual(samples(), [82, 255])
const stale = pending()[1].f
draw(6, 'page')
assert.deepEqual(samples(), [125, 255])
const deadline = pending()[0]
draw(6, 'ui')
draw(6, 'page')
assert.equal(pending()[0], deadline)
stale()
assert.deepEqual(samples(), [125, 255])
assert.equal(run(), 135)
assert.deepEqual(samples(), [240, 255])
// Another interrupted write leaves the first residual alone.
draw(7, 'page')
draw(6, 'page')
run()
assert.deepEqual(samples(), [240, 240])

// Equal pixels can still require a stronger waveform. Flash is rate-limited.
draw(5, 'page')
draw(5, 'full')
assert.equal(screen.dataset.refresh, 'full')
assert.equal(screen.dataset.phase, 'writing')
draw(7, 'page')
run()
assert.deepEqual(samples(), [255, 25])

// Cancel at each full-refresh phase and invoke the displaced callback manually.
lamp.motion = false
draw(6, 'full')
lamp.motion = true
for (const [phase, shade] of [['invert', 109], ['erase', 238]]) {
  clock += 1000
  draw(5, 'full')
  if (phase === 'erase') run()
  assert.equal(screen.dataset.phase, phase)
  const displaced = pending()[1].f
  draw(6, 'ui')
  displaced()
  assert.equal(screen.dataset.refresh, 'full')
  assert.equal(screen.dataset.phase, 'writing')
  assert.deepEqual(samples(), [shade, shade])
  assert.equal(run(), 76)
  assert.deepEqual(samples(), [255, 255])
  assert.equal(jobs.size, 0)
}
motion.matches = true
lamp.invert = true
draw(7, 'full')
assert.deepEqual(samples(), [25, 255])
assert.equal(jobs.size, 0)
const color = () => glass.style.backgroundColor.match(/\d+/g).map(Number)
lamp.brightness = 24
lamp.warmth = 24
sim.light()
assert(color()[0] > color()[2])
dark = true
sim.sleep(true)
const off = color()
lamp.warmth = 0
sim.sleep(false)
assert(color()[2] > off[2])
console.log(
  'Verified 16 gray steps, refresh cadence, cancellation, polarity, reduced motion, sleep and front light',
)
