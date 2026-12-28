#!/usr/bin/env python3
"""Bundle the offline reader and standalone e-paper simulator."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess

os.chdir(Path(__file__).resolve().parent)
root = Path('web')
results = Path('benchmarks/transport')
subprocess.run(['cargo','rustc','-p','inklab','--locked','--release','--target','wasm32-unknown-unknown','--lib','--crate-type','cdylib'],check=True)
wasm = base64.b64encode(Path('target/wasm32-unknown-unknown/release/inklab.wasm').read_bytes()).decode()
data = json.loads((results/'summary.json').read_text())
data['previous'] = json.loads(Path('benchmarks/first/summary.json').read_text())['probes']
data['csv'] = (results/'cases.csv').read_text()
notice = Path('THIRD_PARTY.md').read_text().split('## libc')[0].replace('--','—')


def bundle(out, template, styles, modules):
    scripts = '\n'.join((root/(name+'.js')).read_text() for name in modules)
    page = (root/template).read_text().replace('/*STYLE*/',(root/styles).read_text()).replace('/*JS*/',scripts+'\ninit()')
    page = page.replace('/*WASM*/',wasm).replace('/*DATA*/',json.dumps(data,separators=(',',':')).replace('<','\\u003c'))
    script = page.split('<script>',1)[1].split('</script>',1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    page = page.replace("script-src 'unsafe-inline'",f"script-src 'sha256-{digest}'",1)
    page = page.replace('</head>', '<!--\n'+notice+'\n-->\n</head>',1)
    assert script == page.split('<script>',1)[1].split('</script>',1)[0]
    Path(out).write_text(page)
    print(f"{out} · {len(page.encode()):,} bytes")


bundle('Zero.html', 'index.html', 'style.css', ('book','common','art','reader','import','library','charts','extras'))
bundle('Zero-Simulator.html', 'device.html', 'device.css', ('book','common','art','import','plates','panel','device'))
