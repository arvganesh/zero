import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const p = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const issues = []
  p.setDefaultTimeout(3000)
  p.on('pageerror', (e) => {
    console.error(e)
    issues.push(e.message)
  })
  p.on('console', (e) => {
    if (e.type() === 'error') console.error(e.text())
  })
  p.on('request', (r) => {
    if (r.url().startsWith('http')) issues.push(r.url())
  })
  const screenshot = (name, fullPage = false) =>
    p.screenshot({ path: 'target/' + name + '.png', fullPage })
  const by = (s) => p.locator(s)
  const ready = () => p.waitForSelector('body[data-ready]')
  const click = (s) => by(s).click()
  await p.goto(pathToFileURL(resolve('Zero.html')).href)
  await ready()
  await p.waitForFunction(() => document.querySelector('.slot.ready'))
  await screenshot('reader')
  const initial = await p.evaluate(() => [kernel.stats(2), kernel.stats(0)])
  await p.waitForTimeout(140)
  assert.deepEqual(await p.evaluate(() => [kernel.stats(2), kernel.stats(0)]), initial)
  await by('#capacity').selectOption('21')
  await by('#policy').selectOption('3')
  await p.waitForFunction(() => kernel.stats(2) === 11)
  assert.equal(await by('#slots .ready').count(), 10)
  await by('#policy').selectOption('5')
  await by('#capacity').selectOption('7')
  await p.waitForFunction(() => kernel.stats(2) === 2)

  await click('#next')
  assert.equal(await by('#result').innerText(), 'Cache hit')
  await click('#trace')
  assert.match(await by('#modal').innerText(), /SVC #0/)
  await click('#dismiss')
  await click('#find')
  await by('#query').fill('pear')
  await by('#matches .tocItem').first().waitFor()
  assert((await by('#matches .tocItem').count()) >= 2)
  await click('#dismiss')
  await click('#map')
  assert.equal(await by('.pageTiles button').count(), 16)
  await click('#dismiss')
  await click('#bookmark')
  await p.reload()
  await ready()
  assert.equal(await by('#bookmark').getAttribute('aria-pressed'), 'true')
  await click('#toc')
  await click('#saved')
  await click('.tocItem')
  await click('#style')
  await click('#sizes button:last-child')
  await click('#themes button:last-child')
  await click('#dismiss')
  await screenshot('night')
  await click('#style')
  await click('#themes button:first-child')
  await click('#sizes button:nth-child(3)')
  await click('#dismiss')
  await click('[data-tab="reading"]')
  await screenshot('stats')
  await click('[data-tab="performance"]')
  await click('[data-view="lab"]')
  await screenshot('lab', true)
  await click('[data-g="futex"]')
  assert.match(await by('.bigNum').innerText(), /159.5/)
  const row = await p.waitForFunction(() => document.querySelectorAll('.wide .barline').length >= 8)
  assert(row)

  await click('[data-g="linux"]')
  await by('#metric').selectOption('renders')
  await by('#pattern').selectOption('jump')
  await click('[data-view="library"]')
  await screenshot('library')
  await by('.options').first().click()
  const pocket = p.waitForEvent('download')
  await click('#pocket')
  const file = await pocket
  assert.equal(file.suggestedFilename(), 'Zero-pocket.html')
  const pocketData = readFileSync(await file.path(), 'utf8')
  assert.equal(pocketData.includes('<script'), false)
  assert.equal((pocketData.match(/<section/g) || []).length, 8)
  await click('#dismiss')
  await click('.cover >> nth=1')
  await screenshot('fixture')
  await click('[data-view="library"]')
  await click('.cover >> nth=0')
  await p.setViewportSize({ width: 390, height: 844 })
  await screenshot('phone')
  await click('#mobileInfo')
  await screenshot('phoneinfo')
  await click('#closeInfo')
  await click('[data-view="lab"]')
  await screenshot('mobileLab')
  await click('[data-view="reader"]')
  assert(await p.evaluate(() => document.body.scrollWidth <= innerWidth))
  await p.setViewportSize({ width: 1280, height: 800 })
  execFileSync('python3', ['tests/fixture.py'])
  await by('#upload').setInputFiles('target/sample.epub')
  await p.waitForFunction(
    () => document.querySelector('#booktitle').textContent === 'Five Isles & the Sea',
  )
  assert.match(await by('#spoken').textContent(), /first chapter/)
  assert.equal(await p.evaluate(() => window.bookCodeRan), undefined)
  await click('#next')
  assert.match(await by('#spoken').textContent(), /Last sentence/)
  await p.reload()
  await ready()
  assert.match(await by('#spoken').textContent(), /Last sentence/)
  await by('#upload').setInputFiles('target/broken.epub')
  await by('#dialog[open]').waitFor()
  assert.match(await by('#dialogTitle').innerText(), /open this book/)
  await click('#dismiss')
  await by('#upload').setInputFiles({
    name: 'Poem.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('Two roads over water. '.repeat(800)),
  })
  await p.waitForFunction(() => document.querySelector('#booktitle').textContent === 'Poem')
  const turns = await p.evaluate(() => {
    for (let i = 0; i < 1000; i++) go((i * 13 + 1) % pages.length)
    return [index, pages.length, kernel.stats(0)]
  })
  console.log('Stress navigation', turns)
  assert.equal(turns[0], (999 * 13 + 1) % turns[1])
  assert.equal(turns[2], 1001)
  const settled = await p.evaluate(async () => {
    await new Promise((r) => setTimeout(r, 150))
    const n = kernel.turn(index + 1)
    const ctx = document.querySelector('#sheet').getContext('2d')
    const bytes = (c) => c.getImageData(0, 0, 1000, 1370).data
    const a = bytes(ctx),
      b = bytes(buffers[n & 255].getContext('2d'))
    return !!(n & 256) && a.every((v, i) => v === b[i])
  })
  assert(settled, 'Display must settle on the final cached frame')

  await click('[data-view="reader"]')
  for (const width of [320, 375, 414, 768, 920, 1080, 1280]) {
    await p.setViewportSize({ width, height: 800 })
    for (const v of ['reader', 'library', 'lab']) {
      await click('[data-view="' + v + '"]')
      assert(
        await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        v + ' overflow ' + width,
      )
    }
  }
  await p.setViewportSize({ width: 1160, height: 1060 })
  await p.goto(pathToFileURL(resolve('benchmarks/transport/comparison.svg')).href)
  await screenshot('comparison')
  assert.deepEqual(issues, [])
  console.log('Passed reader, guest fixture, stats, responsive, charts, EPUB, TXT and 1,000 turns')
} finally {
  await browser.close()
}
