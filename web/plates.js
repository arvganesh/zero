// Source of truth for the simulator and the lossless grayscale PDF. Coordinates
// are source pixels. The Kindle PDF viewer may scale the page to fit its viewport.
const plateNames = Object.freeze([
  'The Crossing', 'Type ladder', 'Gray steps', 'Fine lines',
  'Checkerboard', 'White field', 'Inverse checker', 'White field II',
])

function drawPlate(ctx, number) {
  if (!Number.isInteger(number) || number < 1 || number > plateNames.length)
    throw new RangeError('Unknown display plate')
  const c = ctx
  const serif = 'Georgia, "Times New Roman", serif'
  const mono = 'Menlo, "Courier New", monospace'
  const sans = 'Arial, sans-serif'
  const box = (x, y, w, h, value = 0) => {
    c.fillStyle = 'rgb(' + [value, value, value].join(',') + ')'
    c.fillRect(x, y, w, h)
  }
  function label(s, x, y, size, family = sans, align = 'left', weight = 400, gray = 0) {
    c.fillStyle = 'rgb(' + [gray, gray, gray].join(',') + ')'
    c.font = weight + ' ' + size + 'px ' + family
    c.textAlign = align
    c.fillText(s, x, y)
  }
  function paragraph(s, y) {
    const size = 40
    c.font = size + 'px ' + serif
    let line = ''
    for (const word of s.split(/\s+/)) {
      const trial = line ? line + ' ' + word : word
      if (line && c.measureText(trial).width > 1064) {
        label(line, 100, y, size, serif)
        line = word
        y += 54
      } else line = trial
    }
    label(line, 100, y, size, serif)
    return y + 76
  }
  const n = String(number).padStart(2, '0')
  c.save()
  c.setTransform(1, 0, 0, 1, 0, 0)
  c.globalAlpha = 1
  c.globalCompositeOperation = 'source-over'
  c.textBaseline = 'alphabetic'
  box(0, 0, 1264, 1680, 255)
  // Four ink bars, a miniature step wedge.
  for (let i = 0; i < 4; i++) box(88 + 13 * i, 70, 10, 32, 51 * i)
  label('ZERO', 158, 98, 30, sans, 'left', 700)
  label('DISPLAY TEST', 308, 98, 28, mono)
  label(n + ' / 08', 1176, 98, 28, mono, 'right')
  box(88, 132, 1088, 2)
  label(plateNames[number - 1], 88, 252, 92, serif)
  const sub = [
    'A reading sample with fine pen strokes and light shading.',
    'Start at the bottom. Find the smallest line you can read easily.',
    'Count the pairs of neighboring tones you can tell apart.',
    'Look for merged lines or bands. Keep the same zoom throughout.',
    'Study the squares for five seconds, then turn one page.',
    'Look for traces of the previous squares inside the four marks.',
    'Study the reversed pattern for five seconds, then turn one page.',
    'Check whether the faint pattern has switched sides.',
  ]
  label(sub[number - 1], 92, 316, 33)
  if (number === 1) {
    c.save()
    c.translate(88, 343)
    c.scale(1088 / 840, 1088 / 840)
    engraving(c, 1, '#000000', '#ffffff')
    c.restore()
    let baseline = 873
    for (const p of builtIn.chapters[0].text.split('\n\n').slice(0, 3))
      baseline = paragraph(p, baseline)
  } else if (number === 2) {
    const text = 'A white thread on the sea.'
    for (let i = 0; i < 8; i++) {
      const y = 431 + i * 138, size = 24 + i * 6
      label(String(size) + ' px', 92, y, 28, mono)
      label(text, 308, y, size, serif)
      box(88, y + 46, 1088, 2, 204)
    }
    label('SOURCE PIXELS', 92, 1522, 26, mono)
    label('Georgia  /  regular', 1176, 1522, 26, mono, 'right')
  } else if (number === 3) {
    // The labels are the assigned 8-bit values, proceeding in reading order.
    for (let i = 0; i < 16; i++) {
      const x = 88 + (i % 4) * 276, y = 392 + Math.floor(i / 4) * 226
      box(x, y, 260, 170, i * 17)
      if (i === 15) {
        c.strokeStyle = '#999'
        c.lineWidth = 2
        c.strokeRect(x + 1, y + 1, 258, 168)
      }
      label(String(i * 17).padStart(3, '0'), x + 130, y + 206, 27, mono, 'center')
    }
    label('SAME 16 STEPS', 88, 1372, 26, mono)
    label('DARK TO LIGHT', 1176, 1372, 26, mono, 'right')
    for (let i = 0; i < 16; i++) box(88 + i * 68, 1404, 68, 116, i * 17)
  } else if (number === 4) {
    label('WIDTH', 88, 410, 26, mono)
    label('VERTICAL', 470, 410, 26, mono, 'center')
    label('HORIZONTAL', 949, 410, 26, mono, 'center')
    ;[1, 2, 3, 4, 6, 8, 12].forEach((w, i) => {
      const y = 444 + i * 158
      label(String(w) + ' px', 92, y + 65, 28, mono)
      for (let x = 0; x + w <= 432; x += w * 2) box(254 + x, y, w, 112)
      for (let t = 0; t + w <= 112; t += w * 2) box(733, y + t, 432, w)
    })
  } else {
    const x0 = 140, y0 = 410, unit = 164, side = unit * 6
    if (number % 2 === 1) {
      for (let row = 0; row < 6; row++)
        for (let col = 0; col < 6; col++)
          if ((row + col) % 2 === (number === 5 ? 0 : 1))
            box(x0 + col * unit, y0 + row * unit, unit, unit)
    }
    for (const x of [x0 - 19, x0 + side + 16])
      for (const y of [y0 - 19, y0 + side + 16]) {
        box(x, y, 3, y > y0 ? -40 : 43)
        box(x, y, x > x0 ? -40 : 43, 3)
      }
    const note = number % 2 ? '6 × 6 squares   /   164 px each' : 'This entire field should be white.'
    label(note, 632, 1504, 33, serif, 'center')
  }
  box(88, 1560, 1088, 2)
  const foot = ['READING', 'LEGIBILITY', 'TONAL RANGE', 'RESOLUTION',
    'RETENTION  A', 'RESIDUE  A', 'RETENTION  B', 'RESIDUE  B']
  label(foot[number - 1], 88, 1616, 26, mono)
  label('1264 × 1680', 1176, 1616, 26, mono, 'right')
  c.restore()
}
