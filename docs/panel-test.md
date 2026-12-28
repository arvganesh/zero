# Compare the stock Paperwhite with Zero

**Fastest check** · Open [the display test PDF](../samples/Zero-Display-Test.pdf) on the Kindle and **Library → Display test** in [the simulator](../Zero-Simulator.html). Hold plate 5 for five seconds, then turn to plate 6. The area between the four corner marks should be completely white. Any faint squares are a useful clue to how much of the previous image remains.

The PDF is a static, offline book. It runs no code. Its eight pages and the simulator use the same [drawing functions](../web/plates.js), [story](../web/book.js) and [lighthouse engraving](../web/art.js). The PDF embeds a lossless 1264 × 1680 grayscale raster per page. The simulator applies its optical model after drawing. Text antialiasing and line wrapping can vary by platform.

## Set up a repeatable comparison

1. **Stock Kindle** · Copy the original PDF to the Kindle's documents folder by USB. On a Mac, Amazon describes the USB File Manager in Send to Kindle for Mac. Open the PDF in the device's normal reader. Keep the original page layout and disable dark mode for the test. [Amazon's 2026 Paperwhite guide](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html)
2. **Simulator** · Choose Display test from the library. In Display settings, set full refresh to **Every 12** and ghosting to **Normal**. Turn off effects if flashes bother you. Clear residual images with **R** before the initial pass. For a control, repeat with **Every turn**. Change one setting per run.
3. Use portrait orientation and fit the full page. Keep the zoom, lighting, warmth and viewing distance fixed. Hide menus before judging a plate. If comparing photos, keep the camera still and lock exposure and focus. Screenshots cannot capture physical ghosting.

| Plate | What to observe |
|---|---|
| 1 · The Crossing | Look for detail in the sky, lighthouse and water. Check the legibility of the excerpt. |
| 2 · Type ladder | Read from the bottom up. Note the smallest comfortable size in **source pixels**. |
| 3 · Gray steps | Count distinct transitions in the bottom strip, up to 15. The swatches above identify the input values from 0 to 255 in steps of 17. |
| 4 · Fine lines | Record the smallest width with separate stripes in each orientation. Viewer scaling, camera sampling and display resolution can all cause bands. |
| 5 → 6 · Checkerboard to white | Hold 5 for five seconds. Turn once. Grade any residual pattern inside the marked field one second after the image settles. Note any full-screen flash. |
| 7 → 8 · Inverse checker to white | Repeat with the reversed pattern. If the residue reverses too, it follows prior content. A fixed mark may reflect lighting or the surface. |

Use **0** for clear, **1** for barely visible, **2** for visible at reading distance and **3** for distracting. Repeat each pass three times. A full refresh during a checker-to-white turn can clear the effect. Record it separately.

| Pass | Light / refresh | Type px | Gray transitions / 15 | Lines V / H | 5→6 | 7→8 | Flash? |
|---|---|---|---|---|---|---|---|
| Stock PDF | | | | | | | |
| [Stock browser](stock-browser.md) | | | | | | | |
| Simulator · Every 12 | | | | | | | |
| Simulator · Every turn | | | | | | | |

For timing, film both the finger and screen. Count frames from physical contact to the first visible change, then to the settled page. Divide by the recording frame rate. These measurements cover input, software and display together. The simulator is illustrative. The ARM benchmark separately measures software with a mock display. The [first physical observation](stock-browser.md#first-physical-trial) did not include plate scores or timing.

## Rebuild and verify

The static PDF is ready to use. To print it, select actual size on paper large enough for the 4.21 × 5.60 inch page. A printout checks the pattern design and cannot reproduce retention.

Run from the project directory with Python, Pillow, ReportLab, Node and `@napi-rs/canvas` available locally. No browser or server is involved.

```sh
python3 plates.py --check
python3 tests/test_plates.py
```

The first command rebuilds in a temporary directory and compares bytes with the shipped PDF. The original build used Node 22.20.0, @napi-rs/canvas 0.1.100, Pillow 13.0.0 and ReportLab 4.4.10 on macOS with Georgia, Menlo and Arial. Different fonts, compression libraries or rendering versions may produce different bytes. Use `python3 plates.py` to regenerate and `--keep-rasters` to retain the eight grayscale source buffers in `target/plates/`. The second command uses only Python's standard library and checks dimensions, tone values, line widths and every pixel in the four checkerboard test fields.
