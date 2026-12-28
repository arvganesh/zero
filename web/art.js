// An engraving drawn from lines, ink stippling and a repeatable pseudo-random seed.
// All coordinates are in the 840 by 340 illustration viewport.
function engraving(c, seed = 1, ink = '#202d2a', paper = '#fffdf6') {
  let n = seed * 7919 + 31
  const rand = () => (n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296
  const line = (x, y, u, v, w = 1, a = 1) => {
    c.globalAlpha = a
    c.lineWidth = w
    c.beginPath()
    c.moveTo(x, y)
    c.lineTo(u, v)
    c.stroke()
  }
  const shape = (points, color = ink, edge = 0) => {
    c.globalAlpha = 1
    c.fillStyle = color
    c.beginPath()
    points.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)))
    c.closePath()
    c.fill()
    if (edge) {
      c.lineWidth = edge
      c.stroke()
    }
  }
  const oval = (x, y, r, color = ink) => {
    c.globalAlpha = 1
    c.fillStyle = color
    c.beginPath()
    c.arc(x, y, r, 0, Math.PI * 2)
    c.fill()
  }
  c.save()
  c.strokeStyle = ink
  c.lineCap = 'round'
  c.lineJoin = 'round'
  c.beginPath()
  c.rect(0, 0, 840, 340)
  c.clip()
  const sun = 259 + (seed % 3) * 32
  // A stippled sky and distant headland
  for (let i = 0; i < 11500; i++) {
    const x = rand() * 840,
      y = rand() * 202
    if (y < 14 + 24 * Math.sin(x * 0.013) + 25 * rand() || x < rand() * 58 || 840 - x < rand() * 60)
      continue
    line(x, y, x + rand() * 1.4, y, 0.8 + rand(), 0.16 + rand() * 0.32)
  }
  for (let i = 0; i < 210; i++) {
    const x = rand() * 790 + 25,
      y = 70 + rand() * 129
    if (Math.sin(x / 83 + y / 17) + Math.sin(x / 150 - y / 9) > 0.3)
      line(x, y, x + rand() * 50, y, rand() * 1.3, 0.39)
  }
  oval(sun, 119, 55, paper)
  for (let j = -54; j <= 54; j += 3) {
    const d = Math.sqrt(55 * 55 - j * j)
    line(sun - d, 119 + j, sun + d, 119 + j, 1.2, 0.28 + j / 290)
  }
  for (let i = 0; i < 2; i++) {
    const base = 199 + i * 9
    for (let x = 0; x < 840; x += 2.4) {
      const h = 14 + 13 * Math.sin(x * 0.018 + seed + i * 5) + Math.sin(x * 0.065) * 4 + rand() * 4
      const d = Math.min(1, Math.abs(x - 345) / 200)
      line(x, base, x + 4, base - h * d, 1.6, i === 0 ? 0.23 : 0.58)
    }
  }
  line(0, 209, 840, 209, 2)
  // Waves, with light reflected just below the sun
  for (let i = 0; i < 1670; i++) {
    let y = 210 + rand() * 130,
      x = rand() * 840
    if (x < rand() * 50 || 840 - x < rand() * 40 || y > 338 - rand() * 24) continue
    const glint = Math.abs(x - sun) < (y - 130) * rand() * 0.48
    if (glint && rand() < 0.83) continue
    line(
      x,
      y,
      x + (4 + rand() * 30) * (y / 285),
      y + rand() * 1.2 - 0.6,
      (0.35 + rand() * 2.6) * (y / 290),
      0.42 + rand() * 0.57,
    )
  }
  // Distant sloop
  const sx = 135 + (seed % 4) * 29,
    sy = 240
  line(sx, sy - 50, sx, sy, 1.7)
  shape(
    [
      [sx - 1, sy - 48],
      [sx - 1, sy - 7],
      [sx - 27, sy - 7],
    ],
    paper,
    1,
  )
  shape([
    [sx + 3, sy - 39],
    [sx + 18, sy - 7],
    [sx + 3, sy - 7],
  ])
  shape([
    [sx - 26, sy - 4],
    [sx + 25, sy - 4],
    [sx + 17, sy + 3],
    [sx - 20, sy + 3],
  ])
  // Bluff and rows of tilted cuts
  const bluff = [
    [368, 290],
    [393, 266],
    [447, 251],
    [476, 217],
    [513, 205],
    [532, 188],
    [591, 178],
    [648, 182],
    [686, 166],
    [718, 163],
    [740, 171],
    [765, 163],
    [799, 148],
    [840, 142],
    [840, 306],
    [533, 302],
  ]
  shape(bluff)
  c.save()
  c.clip()
  c.strokeStyle = paper
  for (let i = 0; i < 1500; i++) {
    const x = 360 + rand() * 490,
      y = 137 + rand() * 174
    const d = rand() * 33 + 1
    if (Math.sin(x / 21 + Math.sin(y / 45) * 3) + rand() > 0.15)
      line(x, y, x + d * 0.74, y - d, rand() * 1.5 + 0.5, 0.35 + rand() * 0.59)
  }
  for (let i = 0; i < 270; i++) {
    const x = 360 + rand() * 480,
      y = 155 + rand() * 148
    line(x, y, x + rand() * 30, y - rand() * 8, 1.3, 0.67)
  }
  c.restore()
  for (let i = 0; i < 48; i++) {
    let x = 315 + rand() * 514,
      y = 282 + rand() * 32,
      d = 4 + rand() * 24
    shape([
      [x - d, y],
      [x - d * 0.3, y - d * 0.36],
      [x + d * 0.5, y - d * 0.27],
      [x + d, y],
      [x + 0.15 * d, y + 3],
    ])
    line(x - d * 0.4, y - d * 0.29, x + d * 0.35, y - d * 0.23, 1.5, 0.5)
  }
  // Lightkeeper's cottage
  shape(
    [
      [651, 146],
      [690, 146],
      [690, 176],
      [651, 181],
    ],
    paper,
    2.5,
  )
  shape([
    [645, 149],
    [655, 132],
    [689, 132],
    [700, 149],
  ])
  for (const x of [658, 671, 683])
    shape([
      [x, 155],
      [x + 5, 155],
      [x + 5, 167],
      [x, 167],
    ])
  // Tower, lantern and gallery
  c.save()
  c.translate(606, 0)
  shape(
    [
      [-31, 184],
      [-17, 76],
      [17, 76],
      [32, 184],
    ],
    paper,
    3,
  )
  shape([
    [7, 77],
    [17, 77],
    [32, 184],
    [12, 184],
  ])
  for (let y = 82; y < 185; y += 3.1) {
    const w = 17 + (y - 76) * 0.13
    line(-w, y, -w + rand() * 12, y - 2, 1.1, 0.8)
    line(-1 - rand() * 8, y, w, y - 4, 1.2, 0.85)
  }
  for (const y of [96, 126, 156])
    shape([
      [-7, y],
      [-2, y],
      [-2, y + 10],
      [-7, y + 10],
    ])
  shape([
    [-20, 81],
    [-28, 72],
    [28, 72],
    [20, 81],
  ])
  shape(
    [
      [-15, 71],
      [-15, 46],
      [15, 46],
      [15, 71],
    ],
    paper,
    2.8,
  )
  for (let j = -12; j <= 13; j += 8) line(j, 45, j, 71, 2)
  for (let j = -25; j <= 26; j += 5) line(j, 63, j, 72, 1.4)
  line(-26, 63, 26, 63, 2)
  shape([
    [-21, 46],
    [-4, 32],
    [4, 32],
    [21, 46],
  ])
  line(0, 32, 0, 19, 2.4)
  oval(0, 21, 3)
  c.restore()
  for (const [x, y, r] of [
    [424, 92, 16],
    [462, 74, 11],
    [483, 89, 7],
    [89, 136, 7],
    [105, 123, 11],
  ]) {
    c.globalAlpha = 1
    c.beginPath()
    c.moveTo(x - r, y - 4)
    c.quadraticCurveTo(x - r * 0.34, y - 6, x, y + 3)
    c.quadraticCurveTo(x + r * 0.4, y - 5, x + r, y - 3)
    c.lineWidth = r * 0.18
    c.stroke()
  }
  c.restore()
}
