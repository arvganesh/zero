let guest = 'micro',
  metric = 'p50_ns',
  trace = 'mixed'
const metrics = {
  p50_ns: ['Typical turn', 'µs'],
  p95_ns: ['95th percentile', 'µs'],
  mean_work_ns: ['Total work per turn', 'µs'],
  renders: ['Pages rendered', 'pages'],
  wasted: ['Unused predictions', 'pages'],
  hits: ['Cache hits', 'turns'],
}
const friendly = {
  demand: 'On demand',
  ahead: 'Next page',
  adaptive: 'Adaptive',
  smart: 'Smart',
  directional: 'Directional',
  symmetric: 'Symmetric',
}
const num = (v, d = 1) => Number(v.toFixed(d)).toLocaleString('en-US')
const pct = (before, after) => Math.round(100 * (1 - after / before))
const time = (v) => num(v / 1000) + ' µs'
const interval = (r, k) =>
  r[k + '_min'] === undefined ? '' : time(r[k + '_min']) + ' – ' + time(r[k + '_max'])
function bars(items, unit = '', decimals = 1) {
  const max = Math.max(...items.map((x) => x[1]), 0.01)
  return (
    '<div class="bars">' +
    items
      .map(
        ([label, v, kind, title]) =>
          '<div class="barline" title="' +
          esc(title || '') +
          '"><span>' +
          label +
          '</span><div><b class="' +
          kind +
          '" style="width:' +
          (100 * v) / max +
          '%"></b></div><strong>' +
          num(v, decimals) +
          (unit ? ' ' + unit : '') +
          '</strong></div>',
      )
      .join('') +
    '</div>'
  )
}
function graphs() {
  const cases = DATA.cases.filter((r) => r.guest === guest)
  const group = cases.filter((r) => r.trace === 'mixed')
  const base = group.find((r) => r.bpp === 8 && r.mode === 'ahead'),
    smart = group.find((r) => r.mode === 'smart')
  const baseline = DATA.previous.find(
    (r) => r.guest === (guest === 'futex' ? 'linux' : guest) && r.op === 'mono_render',
  )
  const probe = (op) => DATA.probes.find((r) => r.guest === guest && r.op === op)
  const split = (k, u = 'µs') =>
    [base, smart].map((r, i) => [
      i ? 'Smart · 7 × 1 bit' : 'Next · 3 × 8 bit',
      r[k] / (u === 'µs' ? 1000 : 1),
      i ? 'green' : 'grey',
      interval(r, k),
    ])
  const improvement = (k) => pct(base[k], smart[k])
  const compare = (label, k, desc) =>
    '<article class="stat"><div class="row"><h3>' +
    label +
    '</h3><b class="savings">↓ ' +
    improvement(k) +
    '%</b></div>' +
    bars(split(k), 'µs') +
    '<p>' +
    desc +
    '</p></article>'
  const timeMetric = metric.endsWith('_ns')
  const traceRows = cases.filter(
    (r) => r.trace === trace && r.slots === 7 && r.bpp === 1 && r.mode !== 'symmetric',
  )
  const ring = group.filter((r) => r.mode === 'symmetric')
  const timeline = [
    ['Lookup', 'lookup_ns'],
    ['Draw on miss', 'raster_ns'],
    ['Display round trip', 'handoff_ns'],
    ['After reply', 'background_ns'],
  ]
  const byMode = ['demand', 'ahead', 'adaptive', 'directional', 'smart'].map((m) =>
    traceRows.find((r) => r.mode === m),
  )
  const k = metric
  $('#lab').innerHTML = `<div class="mainwrap labwrap">
  <div class="kicker">ARM64 &nbsp; / &nbsp; QEMU &nbsp; / &nbsp; ${DATA.boots} BOOTS PER GUEST</div>
  <div class="row sectiontitle"><h1>Page-turn benchmarks</h1><div class="seg" id="guests"><button data-g="micro" class="${guest === 'micro' ? 'on' : ''}">Microkernel</button><button data-g="linux" class="${guest === 'linux' ? 'on' : ''}">Linux · socket</button><button data-g="futex" class="${guest === 'futex' ? 'on' : ''}">Linux · futex</button></div></div>
  <p class="subtitle">Same 240 requests, from sequential reading to chapter jumps. Each chart uses the median of ${DATA.boots} boots. One millisecond is 1,000 µs.</p>
  <article class="feature">
    <div><div class="kicker">MIXED READING &nbsp; / &nbsp; MEDIAN</div>
    <div class="bigNum">${num(smart.p50_ns / 1000)} <em>µs</em></div>
    <p>Down from ${time(base.p50_ns)}. The reader reused ${smart.hits} pages and drew ${base.renders - smart.renders} fewer than before.</p></div>
    <div class="leadChart"><h3>Typical wait per turn</h3>${bars(split('p50_ns'), 'µs')}<p>Original next-page policy vs. Smart with packed monochrome pixels. Shorter is faster.</p></div>
  </article>
  <div class="duo">
   ${compare('Slower turns · p95', 'p95_ns', '95% of turns finished within this time. A cache miss can still require a full redraw.')}
   ${compare('Average work per turn', 'mean_work_ns', 'Includes preparation after the response. Elapsed work is a useful signal, but battery life needs physical measurements.')}
   <article class="stat"><div class="row"><h3>Active pixel storage</h3><b class="savings">↓ ${improvement('bytes')}%</b></div>${bars(
     [
       ['3 gray pages', base.bytes / 1048576, 'grey'],
       ['7 mono pages', smart.bytes / 1048576, 'green'],
     ],
     'MiB',
     2,
   )}<p>One bit stores black or white. The guest still reserves a shared 6.08 MiB arena for both tests. Browser canvases use a different format.</p></article>
   <article class="stat"><div class="row"><h3>Render alone · p50</h3><b class="savings">↓ ${pct(baseline.p50_ns, probe('mono_render').p50_ns)}%</b></div>${bars(
     [
       ['Copy rows', baseline.p50_ns / 1000, 'grey'],
       ['Direct writes', probe('mono_render').p50_ns / 1000, 'green'],
     ],
     'µs',
   )}<p>Separate packed render probes. The Linux baseline uses the socket build. Writing each row directly avoids two small memory moves. Host load can affect this comparison.</p></article>
  </div>
  <article class="stat wide">
   <h2>What does switching processes cost?</h2>
   <p>Empty round trip, no drawing or pixel reads. The two Linux runs use the same binary. A futex lets the reader and display share one message slot and sleep until the other side replies.</p>
   ${bars(
     ['micro', 'linux', 'futex'].map((g, i) => {
       const r = DATA.probes.find((t) => t.guest === g && t.op === 'ping')
       return [
         ['Microkernel', 'Linux · socket', 'Linux · futex'][i],
         r.p50_ns / 1000,
         g === guest ? 'green' : 'grey',
         interval(r, 'p50_ns'),
       ]
     }),
     'µs',
   )}
   <p>Green marks the selected guest. These figures describe the complete message paths, including their system calls and scheduling.</p>
  </article>
  <article class="stat wide">
   <h2>When does prediction pay off?</h2>
   <p>Choose a reading pattern and a metric. Each strategy has seven packed buffers. Higher is better for cache hits. Lower is better for the other measures.</p>
   <div class="filters"><select aria-label="Reading pattern" id="pattern">${Object.entries({
     mixed: 'Mixed reading',
     forward: 'Forward',
     reverse: 'Backward',
     jump: 'Random jumps',
     burst: 'Rapid bursts',
   })
     .map(
       ([t, v]) =>
         '<option value="' + t + '" ' + (trace === t ? 'selected' : '') + '>' + v + '</option>',
     )
     .join('')}</select>
   <select aria-label="Metric" id="metric">${Object.entries(metrics)
     .map(
       ([m, v]) =>
         '<option value="' + m + '" ' + (metric === m ? 'selected' : '') + '>' + v[0] + '</option>',
     )
     .join('')}</select></div>
   ${bars(
     byMode.map((r) => [
       friendly[r.mode],
       r[k] / (timeMetric ? 1000 : 1),
       r.mode === 'smart' ? 'green' : 'grey',
       interval(r, k),
     ]),
     metrics[k][1],
   )}
   <p>${trace === 'burst' ? 'Bursts model eight taps 0.5 ms apart with a 20 ms gap. Times include estimated waiting for the previous turn.' : 'A hit reuses completed pixels. An unused prediction was evicted before anyone requested it.'}</p>
   <details><summary>Per-policy results and range across boots</summary>
    <div class="scroll"><table><thead><tr><th>Strategy</th><th>Hits / 240</th><th>Renders</th><th>p50</th><th>p95</th><th>p99</th><th>p50 range</th><th>p95 range</th></tr></thead><tbody>
    ${byMode.map((r) => '<tr><th>' + friendly[r.mode] + '</th><td>' + r.hits + '</td><td>' + r.renders + '</td><td>' + time(r.p50_ns) + '</td><td>' + time(r.p95_ns) + '</td><td>' + time(r.p99_ns) + '</td><td>' + interval(r, 'p50_ns') + '</td><td>' + interval(r, 'p95_ns') + '</td></tr>').join('')}
    </tbody></table></div>
   </details>
  </article>
  <div class="duo">
  <article class="stat"><h3>Cost of a wider window</h3>${bars(
    ring.map((r) => [r.slots + ' buffers', r.renders, 'orange']),
    'pages',
  )}<p>Every symmetric window got ${ring[0].hits}/240 hits. The 21-slot version rendered ${ring.at(-1).renders - ring[0].renders} more pages than three slots on this trace.</p></article>
  <article class="stat"><h3>Where the time goes</h3>${bars(
    timeline.map(([name, m]) => [name, smart[m] / 1000, 'green']),
    'µs',
    2,
  )}<p>Mean per turn for Smart, including hits. A separate empty message round trip took ${time(probe('ping').p50_ns)} at the median.</p></article>
  </div>
  <div class="method"><h3>How to read these measurements</h3>
  <p>${esc(DATA.cpu)} · ${DATA.date.slice(0, 10)}. Each boot has ${DATA.warmup} warmups per case, followed by 240 requests. All three configurations draw the same synthetic text and sample every 1,009th pixel. The reply ends the measured wait. Physical input, panel refresh and battery draw are excluded. QEMU timings are sensitive to the host, guest runtime and IPC design. The browser reader runs independently.</p>
  <button id="downloadData" class="outline">${icon('save')} Export raw CSV</button>
  <button id="openFixture">View the test pages ${icon('arrow')}</button></div>
 </div>`
  all('[data-g]').forEach(
    (b) =>
      (b.onclick = () => {
        guest = b.dataset.g
        graphs()
      }),
  )
  $('#pattern').onchange = (e) => {
    trace = e.target.value
    graphs()
    $('#pattern').focus({ preventScroll: true })
  }
  $('#metric').onchange = (e) => {
    metric = e.target.value
    graphs()
    $('#metric').focus({ preventScroll: true })
  }
  $('#downloadData').onclick = () => download('zero-qemu.csv', DATA.csv, 'text/csv')
  $('#openFixture').onclick = () => openBook(fixtureBook)
}
