#!/usr/bin/env python3
"""Paired, order-balanced QEMU measurements. No Kindle or networking required."""
from pathlib import Path
import argparse
import hashlib
import json
from statistics import median
import subprocess
import datetime
import run

OUT = Path('benchmarks/architecture')
TARGET = 'aarch64-unknown-none'
GUESTS = ('micro','uni')


def key(row):
    return (row['trace'], row['bpp'], row['slots'], row['mode'])


def collect(folder, count, commands):
    folder.mkdir(parents=True, exist_ok=True)
    for pair in range(1,count+1):
        for name in GUESTS if pair%2 else GUESTS[::-1]:
            print('Pair',pair,'·',name,flush=True)
            log=run.boot(name,commands[name])
            run.parse(log)
            (folder/f'{name}-{pair}.txt').write_text(log)
    files = [Path('compare_arch.py'),Path('run.py'),Path('.cargo/config.toml'),Path('Cargo.lock'),
             Path('Cargo.toml'),Path('kernel.ld'),*Path('src').rglob('*.rs'),*Path('src').rglob('*.S')]
    files.extend(p for p in Path('uni').rglob('*') if p.is_file() and 'target' not in p.parts
                 and p.suffix in ('.toml','.lock','.ld','.S','.rs'))
    info = dict(pairs=count, utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                qemu=subprocess.check_output(['qemu-system-aarch64','--version'],text=True).splitlines()[0],
                rust=subprocess.check_output(['rustc','--version'],text=True).strip(),
                machine=commands['micro'][1:-2],elf_bytes={n:Path(cmd[-1]).stat().st_size for n,cmd in commands.items()},
                source={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)})
    (folder/'run.json').write_text(json.dumps(info,indent=2)+'\n')


def analysis(folder):
    info=json.loads((folder/'run.json').read_text())
    legacy = (
        info['source']['run.py'] == hashlib.sha256(Path('benchmarks/pre-epd/run.py').read_bytes()).hexdigest()
    )
    for p,value in info['source'].items():
        if legacy and (Path('benchmarks/pre-epd') / p).is_file():
            p = Path('benchmarks/pre-epd') / p
        if hashlib.sha256(Path(p).read_bytes()).hexdigest()!=value:
            raise ValueError(f'Source changed since archived run: {p}')
    cases,probes=[],[]
    reference={'mixed':'65d9b56886c293e1'}
    for pair in range(1,info['pairs']+1):
        check={}
        for name in GUESTS:
            log=(folder/f'{name}-{pair}.txt').read_text()
            if f'DONE {name}' not in log or (name=='micro' and 'PASS EL0' not in log):
                raise ValueError('Incomplete guest log')
            batch,ops=run.parse(log, legacy_transport=legacy)
            for row in batch:
                if reference.setdefault(row['trace'],row['digest'])!=row['digest']:
                    raise ValueError('Frame digest changed')
                # Burst prefetch can differ with the measured backlog.
                counters=tuple(v for k,v in row.items() if not k.endswith('_ns'))
                if row['trace']!='burst' and check.setdefault(key(row),counters)!=counters:
                    raise ValueError('Unmatched reader workloads')
            for dst,src in ((cases,batch),(probes,ops)):
                dst.extend(dict(boot=pair,guest=name,**r) for r in src)
    run.write_csv(folder/'cases.csv',cases)
    run.write_csv(folder/'probes.csv',probes)
    print(sum(r['turns'] for r in cases),'checked turns')
    smart=[r for r in cases if key(r)==('mixed',1,7,'smart')]
    jump=[r for r in cases if key(r)==('jump',1,7,'smart')]
    result=[]
    for label,rows,field in [
        ('Median page wait',smart,'p50_ns'),('95th percentile wait',smart,'p95_ns'),
        ('Mean work per turn',smart,'mean_work_ns'),('Display handoff',smart,'handoff_ns'),
        ('Random jump median',jump,'p50_ns')]:
        a,b=[[r[field]/1000 for r in rows if r['guest']==g] for g in GUESTS]
        diff=[x-y for x,y in zip(a,b,strict=True)]
        result.append(dict(metric=label,micro_us=median(a),uni_us=median(b),
            paired_saving_us=median(diff),lowest_us=min(diff),highest_us=max(diff),
            faster_pairs=sum(d>0 for d in diff)))
        print(label,round(median(a),3),'→',round(median(b),3),'µs, savings',min(diff),max(diff))
    for row in result:
        for name,value in row.items():
            if isinstance(value,float):row[name]=round(value,4)
    run.write_csv(folder/'paired.csv',result)
    chart(folder,info['pairs'],result)


def chart(folder,n,rows):
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="703" viewBox="0 0 1100 703" role="img" aria-labelledby="t d">',
         '<title id="t">Two isolated tasks versus one address space</title>',
         '<desc id="d">QEMU mixed-trace results in microseconds. Each pair of bars uses a separate scale.</desc>',
         '<rect width="1100" height="703" fill="#f8f8f2"/>',
         '<g font-family="Arial, sans-serif" fill="#1e332c">']
    def text(x,y,s,size=16,extra=''):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" {extra}>{s}</text>')
    text(42,46,'INKLAB   /   ARM64   /   QEMU',14,'font-weight="700" letter-spacing="2" fill="#18614f"')
    text(42,94,'One address space or two tasks?',40,'font-family="Georgia, serif"')
    text(42,128,f'{n} boot pairs   ·   Smart cache   ·   7 packed pages   ·   Mixed reading except final row   ·   Lower is faster',17)
    for x,c,label in [(42,'#19644f','Microkernel'),(232,'#ac4c28','Single address space')]:
        svg.append(f'<rect x="{x}" y="162" width="16" height="16" rx="3" fill="{c}"/>')
        text(x+24,175,label)
    text(881,175,'Pairs won by direct',16,'font-weight="bold"')
    for i,r in enumerate(rows):
        top=205+82*i
        svg.append(f'<path d="M42 {top} H1056" stroke="#d5ddd4"/>')
        text(42,top+47,r['metric'],18,'font-weight="bold"')
        values=[r['micro_us'],r['uni_us']]
        for j,(v,c) in enumerate(zip(values,['#19644f','#ac4c28'])):
            w=470*v/max(max(values),0.001)
            y=top+16+27*j
            svg.append(f'<rect x="270" y="{y}" rx="4" width="{w:.2f}" height="19" fill="{c}"/>')
            val = (f'{v:.3f}' if v<1 else f'{v:.1f}')
            text(282+w,y+15,val+' µs' if v else 'Below timer resolution',16)
        text(935,top+47,f'{r["faster_pairs"]} / {n}',19)
    text(42,643,'Each row has its own scale. Values are medians across boots. Handoff includes reading samples from a page.',16)
    text(42,671,'The guest uses a synthetic display. These times exclude E Ink refresh, input, storage and energy use.',16)
    (folder/'comparison.svg').write_text('\n'.join(svg+['</g></svg>']))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out',type=Path,default=Path('target/architecture'))
    ap.add_argument('--check',action='store_true',help='Recompute saved evidence without QEMU')
    ap.add_argument('--pairs',type=int,default=6)
    args=ap.parse_args()
    if args.pairs<2 or args.pairs%2: ap.error('use an even pair count of at least two')
    if args.check:
        analysis(OUT)
        return
    micro=run.build('micro')
    subprocess.run(['cargo','build','--release','--locked','--manifest-path','uni/Cargo.toml',
                    '--target',TARGET],check=True)
    uni=Path('uni/target')/TARGET/'release'/'uni'
    collect(args.out,args.pairs,dict(micro=micro,uni=micro[:-1]+[str(uni)]))
    analysis(args.out)


if __name__=='__main__':
    main()
