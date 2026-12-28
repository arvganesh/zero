# Zero on a stock Paperwhite

This trial displays Zero pages on the reader's real screen using its built-in browser. It leaves the installed OS in charge of touch, light, image scaling and refresh. It cannot establish native boot support, optical latency or battery life on its own.

## First physical trial

On the Paperwhite running owner-reported firmware `5.20.3.0.2` (build `5005950001`), the owner confirmed that Zero appeared in the stock browser over Wi-Fi and worked well, with slight ghosting. Separately, pressing **Next** on ordinary story pages produced a dark patch over the text that cleared as the new page appeared. No numeric ghosting score or latency was measured.

The owner saw no black flash in the checkerboard test or between monochrome Rust text pages. All three views use the same page-turn code. In the source images, story pages 1 → 2 change 18.44% of pixels and mix lighter and darker gray transitions. Plates 5 → 6 change 24.45% of pixels, mostly black to white. The Rust text changes in both directions using only black and white. The browser can introduce gray pixels when scaling these images.

The stock reader draws no simulated flash or ghosting. The 16 embedded story images matched the generated PNGs, with large dark areas confined to the chapter artwork. [Amazon's Paperwhite guide, chapter 4](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html#:~:text=On%20occasion%2C%20your%20screen%20may%20seem%20to%20flash) describes occasional flashes during display refresh. The exact cause of this particular patch remains unconfirmed.

## Open the trial

Connect the Kindle and Mac to the same trusted Wi-Fi network. Keep the Mac awake. From the extracted `inklab/` folder, run the following command with Python 3.11 or later.

```sh
python3 stock_trial.py --listen auto --minutes 30
```

On the Kindle, open **Home → ⋮ → Web Browser**. Type the entire printed address into the address bar, including `http://`, the port and the final eight characters. A fresh launch generates a new path. Amazon's [Paperwhite guide, chapter 7](https://d1ergij2b6wmg5.cloudfront.net/kug/kindle_paperwhite_2026/v1/en-US/html/kug.html) describes the browser and the settings for JavaScript and images.

- **Read.** The first page shows *The Crossing*. Tap the right side to advance or the left edge to go back. The center button along the bottom opens the chapter and test menu. The reader includes 16 story pages, eight test plates and four monochrome pages from the Rust renderer.
- **Compare shades.** Try **Next** from story page 1 to 2, then **Back**. Tap the bottom center and choose **Read in black and white**. Wait for the menu to clear, then press **Next** again. The footer reads **B&W**. Compare the two turns, ignoring the moment the mode switches. The same menu switches back to grayscale. Switching preserves the story page and changes only the source shades, with identical line breaks and artwork positions. Repeat in reverse order to check for intermittent flashes.
- **Compare page turns.** On page 1, tap **Next** and observe the text area. Tap **Back** to return to page 1. Tap the bottom center, choose **Turn one page in 5 seconds** and take your hand away. The same page change will happen once. Opening the menu again cancels the timer. A flash during the timed turn can occur without touching the Next button. This comparison alone cannot distinguish the browser's repaint from the panel refresh. Record any marks still visible after the page settles separately.
- **Check the panel.** Choose **Checkerboard → white**, hold plate 5 for five seconds, then tap **Next**. Record any visible flash and any residual squares. Repeat on plates 7 and 8. Compare the result to the [stock PDF and simulator](panel-test.md), noting which viewer you used. The browser may scale the images.
- **Stop.** Press Ctrl-C on the Mac or let the server expire. A fully loaded page needs no more network requests while it remains open. A reload requires a live server. The trial saves no progress.

## Browser measurements

Run `python3 stock_trial.py --listen auto --identify` on trusted Wi-Fi. The first address opens the reader. Open the second address ending in `/id` on the Kindle. Tap near several corners and photograph the values after each tap. The page does not submit or save the measurements. The user agent may reveal software details, so check photographs before sharing.

The [measurement page](../stock/identify.html) shows CSS screen size and viewport separately. Screen size multiplied by the device pixel ratio is an estimate. Compare thin and thick stripes for scaling artifacts at normal zoom. Touch positions are browser coordinates after mapping. Even a numeric match to one device tree cannot identify the board, physical pixel grid, touch controller or installed build. Missing values are reported as unavailable.

## What crosses the network

By default the server sends one self-contained [HTML file](../Zero-Paperwhite.html) over plain HTTP. Only `--identify` adds the second measurement page. The temporary address is for a non-sensitive sample on a trusted network. Anyone who knows it and can reach the Mac can load that sample until expiry. Do not port-forward it or include private books. The server accepts only GET and HEAD for the enabled paths on its specified host. It has no file browser, upload endpoint, tracking or remote controls. It prints a message after transferring a page. That message cannot establish which browser opened the file or whether pixels actually appeared.

## Troubleshooting

- If the page does not open, use the full URL and confirm that both devices are on the same network. Guest Wi-Fi may isolate devices. For a Mac with several interfaces, pass its local Wi-Fi IPv4 address in place of `auto`.
- If only text appears, check that JavaScript and images are enabled in the browser. A script-free copy of the story is embedded for limited browsers.
- If the Kindle cannot reach local HTTP pages, the [display test PDF](../samples/Zero-Display-Test.pdf) works independently of this server. The PDF exercises the Kindle's document viewer.

## Rebuild

The prebuilt file requires no development tools on the Kindle. Run `make stock` on the build machine with the simulator dependencies from [the handoff](../HANDOFF.md), including Node 22 and the canvas package. The stock renderer reuses the simulator's text layout, artwork, plate generator and embedded Rust fixture. It encodes 1264 × 1680 images at 16 gray levels before simulated lighting and ghosting. For each black-and-white story page, levels 0–7 become black and 8–15 become white. The Mac builds all 44 images in advance. The reader requests transparent tap highlights and keeps the previous page visible until the requested image loads. Its application cache holds the requested image and its immediate neighbors. Browser memory use may vary.
