#!/usr/bin/env node
// Offline build with Node 22 and @napi-rs/canvas. Only built-in content is used.
// Rebuild Zero-Simulator.html with build.py after changing the Rust fixture.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { crc32, deflateSync } = require('node:zlib')
const { createCanvas } = require('@napi-rs/canvas')

const root = path.resolve(__dirname, '..')
const output = path.join(root, 'target', 'stock')
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8')
const W = 1264, H = 1680

// Use the exact Wasm module bundled with the simulator. Supply only the DOM
// calls needed by common.js at startup and for canvas allocation.
const binary = read('Zero-Simulator.html').match(/const binary='([^']+)'/)?.[1]
assert.ok(binary, 'Missing simulator Wasm. Run python3 build.py first.')
const document = {
  body: { hasAttribute: (key) => key === 'data-simulator' },
  querySelectorAll: () => [],
  querySelector: () => ({ addEventListener() {} }),
  addEventListener() {},
  createElement(tag) {
    assert.equal(tag, 'canvas')
    return createCanvas(1, 1)
  },
}
const context = vm.createContext({ document, window: { addEventListener() {} }, atob, binary })
for (const name of ['book', 'common', 'art', 'plates']) {
  const filename = 'web/' + name + '.js'
  vm.runInContext(read(filename), context, { filename })
}
const reader = vm.runInContext(`({
  story: builtIn, bitmap: fixtureBook, plateNames, drawPlate, chapterName,
  open(b) { book = b; buffers = []; paginate(); return pages },
  page(i) { drawPage(i, 0, true); return buffers[0].getContext('2d') }
})`, context)

// PNG color type 0, four bits per pixel. Each row starts with filter byte 0.
function chunk(name, bytes) {
  const out = Buffer.alloc(bytes.length + 12)
  out.writeUInt32BE(bytes.length)
  out.write(name, 4, 'ascii')
  bytes.copy(out, 8)
  out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4)
  return out
}
const header = Buffer.alloc(13)
header.writeUInt32BE(W)
header.writeUInt32BE(H, 4)
header[8] = 4
// Match the target levels in web/panel.js before front light, ghosting or motion.
const tones = Uint8Array.from({ length: 256 }, (_, i) =>
  Math.max(0, Math.min(15, Math.round((i - 30) * 15 / 220))))
const linear = Uint8Array.from({ length: 256 }, (_, i) => Math.round(i / 17))
// Quantize the very same story raster, so type, artwork and line breaks stay fixed.
const binaryTones = Uint8Array.from(tones, level => level < 8 ? 0 : 15)
function png(ctx, levels) {
  const { data } = ctx.getImageData(0, 0, W, H)
  const rows = Buffer.alloc((1 + W / 2) * H)
  for (let y = 0, src = 1, dst = 0; y < H; y++) {
    dst++
    for (let x = 0; x < W; x += 2, src += 8) {
      rows[dst++] = (levels[data[src]] << 4) | levels[data[src + 4]]
    }
  }
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(rows, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

const index = { story: [], plate: [], bitmap: [], mono: [] }
const palettes = { story: tones, plate: linear, bitmap: tones, mono: binaryTones }
const files = new Map()
function add(kind, ctx, title, text) {
  const n = index[kind].push({ title, text })
  files.set(`${kind}-${n}.png`, png(ctx, palettes[kind]))
}

const pages = reader.open(reader.story)
assert.equal(pages.length, 16, 'Check the local Georgia font and pagination')
const story = reader.story.chapters.map((ch) => ch.text).join('\n')
const normalize = (s) => s.replace(/\s+/gu, ' ').trim()
pages.forEach((page, i) => {
  // Keep original paragraph breaks while providing exactly the words on screen.
  const text = story.slice(page.pos, pages[i + 1]?.pos).trim()
  assert.equal(normalize(text), normalize(page.lines.map((l) => l.line).join(' ')))
  const ctx = reader.page(i)
  add('story', ctx, reader.chapterName(i), text)
  add('mono', ctx, reader.chapterName(i), text)
})

assert.equal(reader.plateNames.length, 8)
const plate = createCanvas(W, H).getContext('2d')
reader.plateNames.forEach((name, i) => {
  reader.drawPlate(plate, i + 1)
  add('plate', plate, name, `Display test ${i + 1} of 8. ${name}.`)
})

reader.open(reader.bitmap)
for (let i = 0; i < 4; i++) {
  const label = `Rust bitmap ${i + 1}`
  add('bitmap', reader.page(i), label, `${label}. The Crossing, monochrome test page ${i + 1}.`)
}

fs.mkdirSync(output, { recursive: true })
for (const [filename, data] of files) fs.writeFileSync(path.join(output, filename), data)
fs.writeFileSync(path.join(output, 'pages.json'), JSON.stringify(index, null, 2) + '\n')
console.log(`Rendered ${files.size} page images in ${output}`)
