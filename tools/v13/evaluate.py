"""Trusted side only. Publish counts, never source coordinates."""
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
import csv, sys
from runtime.phase16 import digest,read
from tools.v12.transfer.score import static,require


def table(path,rows):
    with path.open('w',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def evaluate(root,out,old=None):
    seal=read(root/'seal.json')
    for k,f in [('truth','truth.json'),('public','public/public.json'),('predictions','forward/freeze.json'),('predictions','reverse/freeze.json')]:
        require(digest(root/f)==seal[k],'seal')
    truth=read(root/'truth.json')
    public=read(root/'public/public.json')
    freeze=read(root/'forward/freeze.json')
    require(truth.keys()==freeze.keys()==public.keys(),'coverage')
    perf=read(root/'forward/perf.json')
    groups=defaultdict(list)
    pairs=defaultdict(list)
    misses=[]
    for n,l in truth.items():
        packet=root/'public'/n
        require(digest(packet/'challenge.json')==public[n],'packet')
        for p,h in read(packet/'challenge.json')['inputs'].items():
            require(digest(packet/p)==h,'file')
        for order in ['forward','reverse']:
            require(digest(root/order/(n+'.json'))==freeze[n],'replay')
        d=read(root/'forward'/(n+'.json'))
        arms=d['arms']
        if old:
            prior=read(old/'forward/results'/(n+'.json'))
            for a,b in [('C0','r11'),('C1','transfer')]:
                require(all(arms[a][k]==prior[b][k] for k in ['spans','replies']),'legacy')
        t=l['target']
        def hit(spans):
            return any(p=='unit.sv' and lo<=t<=hi for p,lo,hi in spans)
        def lines(spans):
            return {(p,i) for p,a,b in spans for i in range(a,b+1)}
        base=arms['C0']['spans']
        supported=hit(d.get('support',[]))
        if not hit(arms['C1']['spans']) and l['variant']=='renamed' and not supported:
            edges=[e for e in d.get('edges',[]) if e['location']['start_line']<=t<=e['location']['end_line']]
            misses.append(dict(case=len(misses)+1,family=l['family'],ast=any(a['start_line']<=t<=a['end_line'] for a in d.get('assignments',[])),edges=len(edges),dynamic_controls=sum(e['kind']=='CONTROL' and (e.get('target_select') or {}).get('kind')=='element' and e['target_select'].get('index') is None for e in edges)))
        rows={}
        for a,r in arms.items():
            z=static(r,t,a!='C0')
            require(not z['citation_errors'],'citation')
            sl=d.get('slices',[{},{}])[int(a in ('C3','C4','null'))]
            rejected=r['audit'].get('rejected',[])
            z.update(wait_seed=d.get('wait') in sl.get('roots',[]),slice=hit(sl.get('spans',[])),support=supported,
                     fit=hit(base) or any(hit([s]) and len(base)+1<=len(base)*6//5 and len(lines(base+[s]))<=len(lines(base))*6//5 for s in d.get('support',[])),
                     rejected_groups=len(rejected) if isinstance(rejected,list) else 0,
                     nodes=sl.get('work',{}).get('nodes',0),edges=sl.get('work',{}).get('edges',0),
                     unique_lines=len(lines(r['spans'])),reply_bytes=sum(q['bytes'] for q in r['replies']),
                     all_arm_seconds=perf[n][0],worker_peak_kib=perf[n][1])
            rows[a]=z
            groups[l['set'],l['variant'],a].append(z)
        for x,y in [('C1','C2'),('C1','C3'),('C2','C4'),('post','C4'),('M1','C3'),('M2','C4'),('C3','C4'),('C1','C4')]:
            for m in ('pool','two','top5'):
                for family in ('ALL',l['family']):
                    pairs[l['set'],l['variant'],family,x,y,m].append((rows[x][m],rows[y][m]))
    out.mkdir(exist_ok=True,parents=True)
    table(out/'ablation.csv',[dict(dataset=s,variant=v,arm=a,n=len(g),**{k:round(mean(z[k] for z in g),6) for k in g[0] if k!='fallback'}) for (s,v,a),g in sorted(groups.items())])
    table(out/'paired.csv',[dict(dataset=s,variant=v,family=f,before=x,after=y,metric=m,both=g.count((1,1)),lost=g.count((1,0)),gain=g.count((0,1)),neither=g.count((0,0))) for (s,v,f,x,y,m),g in sorted(pairs.items())])
    omitted=[]
    for (s,v,f,x,y,m),g in sorted(pairs.items()):
        if f=='ALL':
            continue
        counts=Counter(pairs[s,v,'ALL',x,y,m])-Counter(g)
        if counts:
            omitted.append(dict(dataset=s,variant=v,excluded=f,before=x,after=y,metric=m,
                                both=counts[1,1],lost=counts[1,0],gain=counts[0,1],neither=counts[0,0]))
    table(out/'leave-one-out.csv',omitted)
    if misses:
        table(out/'missing.csv',misses)


if __name__=='__main__':
    evaluate(*map(Path,sys.argv[1:]))
