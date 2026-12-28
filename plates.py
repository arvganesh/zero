"""Build the static display test PDF from the same canvases as the simulator.

Requires Python with Pillow and reportlab, Node with @napi-rs/canvas, and local
fonts. No browser, network, web server or device is needed.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PDF = HERE / "samples" / "Zero-Display-Test.pdf"
WIDTH, HEIGHT = 1264, 1680
DPI = 300
COUNT = 8

# Node uses the same local drawing functions as Zero. Save only the single
# gray channel after checking neutrality. There is no browser or remote fetch.
RASTER = """
const fs = require('node:fs')
const { createCanvas } = require('@napi-rs/canvas')
const source = ['book', 'art', 'plates'].map(name => fs.readFileSync('web/'+name+'.js','utf8')).join('\\n')
const { plateNames, drawPlate } = Function(source+'\\nreturn {plateNames,drawPlate}')()
if (plateNames.length !== 8) throw new Error('Expected eight display test plates')
const ctx = createCanvas(1264, 1680).getContext('2d')
plateNames.forEach((name, i) => {
  drawPlate(ctx, i + 1)
  const { data } = ctx.getImageData(0, 0, 1264, 1680)
  const pixels = Buffer.alloc(1264*1680)
  for (let k = 0; k < data.length; k+=4) {
    if (data[k] !== data[k+1] || data[k] !== data[k+2] || data[k+3] !== 255)
      throw new Error('Expected neutral opaque pixels on plate '+(i+1))
    pixels[k/4]=data[k]
  }
  fs.writeFileSync(process.argv[1]+'/'+(i+1)+'.gray', pixels)
})
console.log('Rendered '+plateNames.length+' plates offline via Skia')
"""


def read_planes(folder):
    for i in range(1, COUNT+1):
        pixels = (folder/f"{i}.gray").read_bytes()
        if len(pixels) != WIDTH*HEIGHT:
            raise ValueError(f"Unexpected canvas size on plate {i}")
        yield pixels


def compose(folder, out):
    from PIL import Image
    from reportlab import rl_config
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    # A single lossless DeviceGray image per page retains the exact test values.
    # Fixed metadata and deterministic Flate streams permit bytewise verification.
    rl_config.useA85 = 0
    size = (WIDTH*72/DPI, HEIGHT*72/DPI)
    doc = Canvas(str(out), pagesize=size, invariant=1, pageCompression=1, pdfVersion=(1, 4))
    doc.setTitle('Zero Display Test')
    doc.setAuthor('Zero')
    doc.setSubject('Eight grayscale plates for print, simulator and E Ink comparison')
    titles = ['The Crossing', 'Type ladder', 'Gray steps', 'Fine lines',
              'Checkerboard', 'White field', 'Inverse checker', 'White field II']
    for i, pixels in enumerate(read_planes(folder)):
        image = Image.frombytes('L', (WIDTH, HEIGHT), pixels)
        key = f'plate-{i+1}'
        doc.bookmarkPage(key)
        doc.addOutlineEntry(f'{i+1}. {titles[i]}', key)
        doc.drawImage(ImageReader(image), 0, 0, width=size[0], height=size[1])
        doc.showPage()
    doc.save()


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--check', action='store_true', help='regenerate and compare to the committed PDF')
    arg.add_argument('--keep-rasters', action='store_true', help='keep raw grayscale reference files in target/plates')
    args = arg.parse_args()
    (HERE/'target').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HERE/'target') as tmp:
        temp = Path(tmp)
        folder = HERE/'target'/'plates' if args.keep_rasters else temp
        folder.mkdir(exist_ok=True)
        subprocess.run(['node', '-e', RASTER, str(folder)], cwd=HERE, check=True, timeout=90)
        path = temp/'display.pdf'
        compose(folder, path)
        if args.check:
            if path.read_bytes() != PDF.read_bytes():
                raise SystemExit('PDF differs. Compare local Skia, Georgia, Menlo, Arial and reportlab versions.')
            print('PDF matches the saved copy byte for byte.')
        else:
            PDF.parent.mkdir(exist_ok=True)
            path.replace(PDF)
            print(f'{PDF.name} · {PDF.stat().st_size:,} bytes')


if __name__ == '__main__':
    main()
