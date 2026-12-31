"""Recount frozen portfolios and separate screening failures from verification failures."""
import argparse
from collections import Counter
from pathlib import Path
import json

from tools.v14r2.isolation import read,digest
from tools.v14r2.spectrum import require
from tools.v161.evaluate import STRATEGIES, CAP, group

DOC=Path(__file__).resolve().parents[2]/'docs/v1.6.1'


def inspect(report,selected):
    selected=Path(selected)
    require(digest(selected/'seal.json')==report['seal'],'wrong cohort')
    seal=read(selected/'seal.json')
    rows=report['rows']
    require(rows.keys()==seal.keys(),'missing input')
    results={}
    for key,h in seal.items():
        require(Path(key).name==key and key not in ('.','..'),'bad id')
        f=selected/(key+'.json')
        require(digest(f)==h,'changed choices')
        src=read(f)
        row=rows[key]
        require(src['simulations']==sum(c['result']['simulations'] for c in src['candidates'].values())
                ==row['public_runs']-1,'cost drift')
        one={}
        for s in STRATEGIES:
            c=src['choices'][s]
            m=row['results'][s]
            order=c['tried']
            require(len(order)==len(set(order))==min(src['count'],CAP)==m['tested'],'size')
            ok=[i for i in order if src['candidates'][str(i)]['result']['status']=='PASS']
            require(c['passing']==ok and c['first']==m['first']==next(iter(ok),None)
                    and len(ok)==m['public'],'public verdict')
            require(not m['extra'] or (ok and row['extra_original_failures']>0),'hidden verdict')
            one[s]=dict(first_index=order.index(ok[0])+1 if ok else None,
                        kind=src['candidates'][str(ok[0])]['kind'] if ok else None)
        results[key]=dict(pool=src['count'],status=dict(Counter(
            c['result']['status'] for c in src['candidates'].values())),strategy=one)
    return results


def summarize(report,details):
    rows=report['rows']
    require(rows.keys()==details.keys(),'missing audit')
    named=[k for k,r in rows.items() if r.get('variant','named')=='named']
    require(group([rows[k] for k in named])==report['summary'],'total drift')
    gains=Counter()
    for k,r in rows.items():
        d=details[k]
        for s,m in r['results'].items():
            pos=d['strategy'][s]['first_index']
            require((pos is None)==(m['public']==0) and
                    (pos is None or 1<=pos<=m['tested']<=CAP),'selection position')
            require(type(m['extra']) is bool and (not m['extra'] or m['public']>0)
                    and m['unique_pass']==(m['public']==1 and m['extra']),'unverified result')
        if k in named:
            a,b,c=[r['results'][s]['extra'] for s in STRATEGIES]
            gains['added_by_structure']+=int(b and not a)
            gains['lost_by_structure']+=int(a and not b)
            gains['added_by_model']+=int(c and not b)
            gains['lost_by_model']+=int(b and not c)
    if 'anonymized' in report:
        by_pair={}
        for k,r in rows.items():
            by_pair.setdefault(r['pair'],{})[r['variant']]=r
        require(len(by_pair)*2==len(rows) and all(set(p)=={'named','anonymous'} and
                p['named']['family']==p['anonymous']['family'] for p in by_pair.values()),'pairing')
        require(group([p['anonymous'] for p in by_pair.values()])==report['anonymized'],'anonymous total')
        for s in STRATEGIES:
            require(report['same'][s]==sum(p['named']['results'][s]==p['anonymous']['results'][s]
                                          for p in by_pair.values()),'rename drift')
    sensitivity={}
    for s in STRATEGIES:
        sensitivity[s]={str(b):sum(bool(rows[k]['results'][s]['extra'] and
                         details[k]['strategy'][s]['first_index']<=b) for k in named)
                         for b in (1,2,4,8,12,16,20,24)}
    return dict(public_runs=sum(r['public_runs'] for r in rows.values()),
                extra_runs=sum(r['additional_runs'] for r in rows.values()),
                differences=dict(gains),budget_sensitivity=sensitivity)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('name',choices=('external','stress','history'))
    p.add_argument('--selected',type=Path)
    args=p.parse_args()
    report=read(DOC/(args.name+'.json'))
    if args.selected:
        details=inspect(report,args.selected)
        print(json.dumps(dict(seal=report['seal'],details=details,
                              counts=summarize(report,details)),indent=2,sort_keys=True))
    else:
        obj=read(DOC/(args.name+'-audit.json'))
        require(obj['seal']==report['seal'] and summarize(report,obj['details'])==obj['counts'],'audit drift')
        print(args.name,report['summary'],obj['counts']['differences'])


if __name__=='__main__':
    main()
