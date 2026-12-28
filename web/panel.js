// Optical approximation, independent of the page cache and the measured IPC path.
// Displayed reflectance and the last commanded gray level are different states.
// A partial update leaves unchanged pixels alone, including their older residual.
const W = 1264,
  H = 1680
const frame = paperCanvas(W, H)
const paint = frame.getContext('2d', { alpha: false, willReadFrequently: true })
const panel = (() => {
  const screen = $('#screen')
  const output = screen.getContext('2d', { alpha: false })
  const image = output.createImageData(W, H)
  const rgb = new Uint32Array(image.data.buffer)
  const pixels = W * H
  const reflectance = new Uint8Array(pixels)
  let commanded = new Uint8Array(pixels)
  let spare = new Uint8Array(pixels)
  const grays = Uint32Array.from(
    { length: 256 },
    (_, i) => 0xff000000 | ((25 + Math.round(i * 0.9)) * 0x10101),
  )
  const tones = Uint8Array.from(
    { length: 256 },
    (_, i) => 17 * Math.max(0, Math.min(15, Math.round(((i - 30) * 15) / 220))),
  )
  const linear = Uint8Array.from({ length: 256 }, (_, i) => 17 * Math.round(i / 17))
  let pendingFull = false
  let started = false,
    timer,
    latest = 0,
    lastFlash = -Infinity,
    turns = 0
  const reduced = matchMedia('(prefers-reduced-motion: reduce)')
  const midpoint = (r, b) => (b < r ? r + 3 * b : 3 * r + b) >> 2
  const reversal = (r) => 212 - ((r * 173) >> 8)
  // Recover the visible phase only on interruption, before reusing the target.
  // A pixel left alone by the old write retains its original ghost history.
  function keepPreview() {
    const phase = screen.dataset.phase
    if (phase === 'erase') {
      reflectance.fill(232)
      commanded.fill(232)
    } else if (phase === 'invert') {
      for (let i = 0; i < pixels; i++) commanded[i] = reflectance[i] = reversal(reflectance[i])
    } else {
      for (let i = 0; i < pixels; i++) {
        if (commanded[i] !== spare[i])
          commanded[i] = reflectance[i] = midpoint(reflectance[i], spare[i])
      }
    }
  }
  function light() {
    const dark = document.body.classList.contains('dark')
    const ambient = dark ? 32 : 196
    const level = state === 'sleep' ? 0 : lamp.brightness / 24
    const warmth = lamp.warmth / 24
    const base = ambient + (252 - ambient) * Math.pow(level, 0.65)
    const warm = (dark ? 1 : 0.68) * warmth * Math.sqrt(level)
    $('#glass').style.backgroundColor =
      'rgb(' +
      [base, base * (0.997 - 0.2 * warm), base * (0.966 - 0.47 * warm)].map(Math.round).join(',') +
      ')'
  }
  function draw(mode = 'ui') {
    light()
    const data = paint.getImageData(0, 0, W, H).data
    const invert = lamp.invert && state !== 'sleep'
    const before = commanded,
      target = spare
    const palette = book.plates ? linear : tones
    const animate = started && lamp.motion && !reduced.matches
    let first = 0
    if (timer !== undefined) {
      // An identical repaint keeps the original deadline. A full refresh
      // request still upgrades a partial write, even with the same image.
      if (animate && (mode !== 'full' || pendingFull)) {
        for (; first < pixels; first++) {
          const v = palette[data[first * 4 + 1]]
          if (target[first] !== (invert ? 255 - v : v)) break
        }
        if (first === pixels) return
      }
      clearTimeout(timer)
      keepPreview()
    }
    const id = ++latest
    // Source drawings are neutral ink on white or the reader's near-neutral ivory.
    for (let i = first; i < pixels; i++) {
      const v = palette[data[i * 4 + 1]]
      target[i] = invert ? 255 - v : v
    }
    const page = mode === 'page'
    if (page) turns++
    // A canceled refresh still owes a clean write, even if the user has
    // already moved to another page or opened a menu.
    const full = pendingFull || !started || mode === 'full' || (page && turns >= lamp.interval)
    pendingFull = full
    if (full) turns = 0
    const flash = full && animate && performance.now() - lastFlash > 850
    const gain = [0.005, 0.021, 0.085][lamp.ghost]
    const delay = mode === 'ui' ? 76 : lamp.speed
    const kind = full ? 'full' : page ? 'partial' : 'controls'
    screen.dataset.refresh = kind
    screen.dataset.phase = 'writing'
    screen.dataset.updates = String(id)
    // Each scheduled phase runs at most once. Bursts of input replace the pending
    // target, never drawing a superseded page after the latest one has settled.
    const show = () => output.putImageData(image, 0, 0)
    function finish() {
      if (id !== latest) return
      for (let i = 0; i < pixels; i++) {
        const b = target[i],
          a = before[i],
          r = reflectance[i]
        const v = full
          ? b
          : a === b
            ? r
            : Math.max(
                0,
                Math.min(
                  255,
                  Math.round(b + (a - b) * (b > a ? gain : gain * 0.45) + (r - a) * 0.38),
                ),
              )
        reflectance[i] = v
        rgb[i] = grays[v]
      }
      show()
      commanded = target
      spare = before
      started = true
      pendingFull = false
      timer = undefined
      screen.dataset.phase = 'settled'
    }
    if (!animate) {
      finish()
      return
    }
    if (flash) {
      lastFlash = performance.now()
      // Muted polarity reversal, followed by an erase and a clean write.
      for (let i = 0; i < pixels; i++) rgb[i] = grays[reversal(reflectance[i])]
      show()
      screen.dataset.phase = 'invert'
      timer = setTimeout(
        () => {
          if (id !== latest) return
          rgb.fill(grays[232])
          show()
          screen.dataset.phase = 'erase'
          timer = setTimeout(finish, Math.max(68, delay * 0.62))
        },
        Math.max(76, delay * 0.7),
      )
    } else {
      // Blackening pixels lead whitening pixels. No scrolling or sliding sheets.
      for (let i = 0; i < pixels; i++) {
        const r = reflectance[i],
          b = target[i]
        rgb[i] = grays[before[i] === b ? r : midpoint(r, b)]
      }
      show()
      timer = setTimeout(finish, delay)
    }
  }
  return { draw, light }
})()
