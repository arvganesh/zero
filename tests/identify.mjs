import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const browser = await chromium.launch({channel:'chrome', headless:true})
try {
  const page = await browser.newPage({viewport:{width:632,height:840}, deviceScaleFactor:2, hasTouch:true})
  const url = pathToFileURL(resolve('stock/identify.html')).href
  const requests = [], errors = []
  page.on('request', r => requests.push(r.url()))
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => Object.defineProperty(navigator,'deviceMemory',{value:undefined}))
  await page.goto(url)
  const text = id => page.locator('#'+id).textContent()
  assert.equal(await text('viewport'),'632 × 840')
  assert.equal(await text('ratio'),'2')
  assert.equal(await text('estimate'),'1264 × 1680')
  assert.equal(await text('memory'),'Unavailable')
  assert.equal(await text('agent'),await page.evaluate(()=>navigator.userAgent))
  await page.touchscreen.tap(90,100)
  assert.equal(await text('seen'),'Yes')
  assert.equal(await text('event'),'touchstart')
  assert.equal(await text('client'),'90, 100')
  assert.equal(await text('page'),'90, 100')
  assert.deepEqual(await page.locator('#grid').evaluate(c=> {
    const d=c.getContext('2d').getImageData(0,0,3,1).data
    return [d[0],d[4],d[8]]
  }),[0,255,0])
  await page.setViewportSize({width:320,height:600})
  await page.waitForFunction(()=>document.getElementById('viewport').textContent==='320 × 600')
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  assert.deepEqual(requests,[url])
  assert.deepEqual(errors,[])
  console.log('Browser measurement test passed')
} finally { await browser.close() }
