"""R2 offline evaluator-side verification by independent traversal of raw sealed outputs."""
import json
from fractions import Fraction
from pathlib import Path
import argparse
from statistics import mean
import sys

def read(path):
    return json.loads(path.read_text())


def recompute(root, name):
    """Independent cross-check restricted to this small, complete, no-truncation panel."""
    if not __debug__:
        raise ValueError('assertions required')
    truth=read(root/name/'truth.json')
    directory=root/('rank-'+name)
    tuples=[]
    verified=0
    compact_check=0
    for k,t in truth.items():
        file=k+'.json'
        assert (directory/'forward'/file).read_bytes()==(directory/'reverse'/file).read_bytes()
        p=read(directory/'forward'/file)
        source=(root/name/'public'/k/'unit.sv').read_text().splitlines()
        def matches(span):
            path,a,b=span
            assert path=='unit.sv' and 1<=a<=b<=len(source)
            return a<=t['target']<=b
        def item_span(item):
            s=item['source']
            start,end=s['start_line'],s['end_line']
            assert s['excerpt']=='\n'.join(source[start-1:end])
            return (s['path'],start,end)
        data=dict(family=t['family'],variant=t['variant'],pair=t['pair'])
        for arm in 'SFCH':
            r=p['arms'][arm]
            count=0
            tails={}
            lines=set()
            for g in r['groups']:
                count+=len(g['spans'])
                assert count==g['tail']
                for path,start,end in g['spans']:
                    key=(path,start,end)
                    assert key not in tails
                    tails[key]=count
                    lines.update(range(start,end+1))
            assert count<=64 and len(lines)<=96
            first=min((n for s,n in tails.items() if matches(s)), default=None)
            seen=set()
            assert len(r['packets'])==2
            for pack,limit in zip(r['packets'],[12000,16000]):
                assert len(json.dumps(pack,separators=(',',':')).encode())<=limit
                for item in pack['items']:
                    span=item_span(item)
                    assert tails[span]==item['tail'] and span not in seen
                    seen.add(span)
                    verified+=1
            data[arm]=dict(pool=first!=None,top5=first!=None and first<=5,
                           rr=Fraction(1,first) if first else Fraction(0),two=any(matches(s) for s in seen),
                           tail=first)
            if arm=='H' and p['compact']:
                pack=p['compact']
                assert len(json.dumps(pack,separators=(',',':')).encode())<=4096
                compact=[]
                for item in pack['items']:
                    span=item_span(item)
                    assert tails[span]==item['tail'] and span not in compact
                    compact.append(span)
                    compact_check+=1
                data['compact']=any(matches(s) for s in compact)
                data['first_compact']=matches(compact[0]) if compact else False
                data['only_top5']=any(matches(s) and tails[s]<=5 for s in compact)
        assert bool(p['compact'])==(p['route']=='EVIDENCE')
        tuples.append(data)

    def stats(chunk):
        out={}
        for arm in 'SFCH':
            out[arm]=dict(n=len(chunk),pool=sum(i[arm]['pool'] for i in chunk),
                          top5=sum(i[arm]['top5'] for i in chunk),
                          mrr=float(mean(i[arm]['rr'] for i in chunk)),
                          two=sum(i[arm]['two'] for i in chunk))
        use=[i for i in chunk if 'compact' in i]
        out['compact']=dict(used=len(use),hits=sum(i['compact'] for i in use),
                           miss=sum(not i['compact'] for i in use),
                           first=sum(i['first_compact'] for i in use),top5=sum(i['only_top5'] for i in use))
        out['H_vs_S']={m:{'wins':sum(i['H'][m] and not i['S'][m] for i in chunk),
                           'losses':sum(i['S'][m] and not i['H'][m] for i in chunk)} for m in ['two','top5']}
        return out
    family={f:{v:stats([r for r in tuples if r['family']==f and (v=='both' or r['variant']==v)])
               for v in ('both','plain','renamed')} for f in sorted(set(r['family'] for r in tuples))}
    macro={arm:{metric:mean(d['both'][arm][metric]/(d['both'][arm]['n'] if metric!='mrr' else 1)
                             for d in family.values()) for metric in ('pool','top5','two','mrr')} for arm in 'SFCH'}
    agreements={}
    for arm in 'SFCH':
        pairs={p:[r[arm] for r in tuples if r['pair']==p] for p in set(r['pair'] for r in tuples)}
        assert all(len(v)==2 for v in pairs.values())
        agreements[arm]=dict(pairs=len(pairs),joint=sum(v[0]==v[1] for v in pairs.values()),
                             both_miss=sum(not any(z['two'] for z in v) for v in pairs.values()))
    return dict(overall=stats(tuples),macro=macro,family=family,arms_citations=verified,
                compact_citations=compact_check,paired=agreements)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    summary = {s:recompute(args.input,s) for s in ('panel','public_ip')}
    with args.out.open('x') as stream:
        json.dump(summary, stream, sort_keys=True, indent=2)
