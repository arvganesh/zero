"""Draw a portable, source-linked summary of the verified same-boot comparisons."""
from html import escape
from pathlib import Path
import json
import sys

base = Path(__file__).parent
path = Path(sys.argv[1]) if len(sys.argv)>1 else base/'benchmarks/transport'
summary = json.loads((path/'summary.json').read_text())
if not {'linux','micro'}.issubset({r['guest'] for r in summary['cases']}):
    raise ValueError('Report requires a both-guest run')

out=['''<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 1160 800" width="1160" height="800">
<title>Zero page-turn comparison</title>
<desc>Paired mixed trace across two ARM64 guests, then the number of pages rendered for random jumps.</desc>
<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#172f28} .num{font-family:Menlo,Consolas,monospace;font-size:15px}.sub{fill:#52645b;font-size:15px}.head{font-size:21px;font-weight:600}.top{font-family:Georgia,serif;font-size:42px}.key{font-size:14px;font-weight:600;letter-spacing:1.2px;fill:#12654e}</style>
<rect width="1160" height="800" fill="#f4f5ef"/>''']
def label(x,y,s,kind='sub',align='start'):
    out.append(f'<text text-anchor="{align}" x="{x}" y="{y}" class="{kind}">{escape(str(s))}</text>')
def rect(x,y,w,h,color,r=3):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{color}"/>')
def find(guest,mode,bpp=1,trace='mixed'):
    return next(r for r in summary['cases'] if (r['guest'],r['mode'],r['bpp'],r['trace'],r['slots'])==(guest,mode,bpp,trace,3 if bpp==8 else 7))
def chart(x,y,title,description,rows,unit):
    rect(x,y,528,251,'#fffefa',14)
    label(x+24,y+36,title,'head')
    label(x+24,y+63,description)
    peak=max(row[1] for row in rows)
    for i,(name,v) in enumerate(rows):
        top=y+90+i*39
        label(x+24,top+15,name)
        rect(x+160,top,235,18,'#eef1eb')
        rect(x+160,top,235*v/peak,18,'#a7b3aa' if i%2==0 else '#14654f')
        label(x+503,top+15,f'{v:.0f} {unit}','num','end')
label(42,41,'ZERO    /    ARM64   •   QEMU   /   '+str(summary['boots'])+' BOOTS PER GUEST','key')
label(40,96,'How much work does a page turn take?','top')
rect(42,125,16,16,'#a7b3aa')
label(67,139,'Original    ·    3 grayscale buffers, next-page prediction')
rect(543,125,16,16,'#14654f')
label(568,139,'Updated    ·    7 packed buffers, Smart prediction')
for i,(key,title,description) in enumerate([
    ('p50_ns','Typical wait · microseconds','Median from request to simulated display reply.'),
    ('p95_ns','Slower turns · microseconds','95% of turns completed within this time.'),
    ('mean_work_ns','Average work · microseconds','Includes prediction after the reply. Lower is better.'),
    ('renders','Pages drawn during random jumps','Next vs. Smart, both with seven packed buffers.')]):
    rows=[]
    for guest,g in [('micro','Microkernel'),('linux','Linux')]:
        for mode,bpp in [('ahead',8),('smart',1)]:
            r=find(guest,mode,1 if key=='renders' else bpp,'jump' if key=='renders' else 'mixed')
            rows.append((g,r[key]/(1 if key=='renders' else 1000)))
    chart(42+548*(i%2),169+269*(i//2),title,description,rows,'pages' if key=='renders' else 'µs')
label(42,733,'Each pair uses 240 identical requests per boot. The first three charts mix forward turns, reversals and jumps.')
label(42,760,'Medians across boots. Bar scales vary by chart. The test excludes the physical display and battery draw.')
if any(r['guest']=='futex' for r in summary['cases']):
    out[0]=out[0].replace('1160 800','1160 1060').replace('height="800"','height="1060"')
    opts=[('micro','Microkernel'),('linux','Unix socket'),('futex','Linux futex')]
    probe=lambda key: next(p for p in summary['probes'] if p['guest']==key and p['op']=='ping')
    label(40,807,'INTER-PROCESS COMMUNICATION    /    SAME CACHE AND PAGE FORMAT','key')
    for index in range(2):
        x=42+548*index
        rect(x,832,528,204,'#fffefa',14)
        label(x+24,871,['Empty round trip','Smart page turn'][index],'head')
        values=[(find(g,'smart') if index else probe(g))['p50_ns']/1000 for g,_ in opts]
        for i,((g,name),v) in enumerate(zip(opts,values)):
            y=896+43*i
            label(x+24,y+15,name)
            rect(x+160,y,235,18,'#eef1eb')
            rect(x+160,y,235*v/max(values),18,['#14654f','#a7b3aa','#ce7548'][i])
            label(x+503,y+15,f'{v:.1f} µs','num','end')
out.append('</svg>')
(path/'comparison.svg').write_text('\n'.join(out))
