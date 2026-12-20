"""Evaluator only. Compare structural output before the name-sensitive P0 merge."""
from collections import Counter, defaultdict
from pathlib import Path
import sys

from runtime.phase16 import read, digest
from tools.v12.offline import write
from tools.v12.transfer.score import static, require
from tools.v13.audit import validate_sim


def score(root, oracle):
    seal = read(root/'seal.json')
    for field,path in [('public','public/public.json'),('truth','truth.json'),
                       ('predictions','forward/freeze.json'),('predictions','reverse/freeze.json')]:
        require(digest(root/path)==seal[field], 'changed receipt')
    public = read(root/'public/public.json')
    truth = read(root/'truth.json')
    freeze = read(root/'forward/freeze.json')
    require(public.keys()==truth.keys()==freeze.keys(), 'scope')
    groups = defaultdict(Counter)
    pairs = defaultdict(dict)
    for n,label in truth.items():
        packet = root/'public'/n
        require(digest(packet/'challenge.json')==public[n], 'packet')
        for path,h in read(packet/'challenge.json')['inputs'].items():
            require(digest(packet/path)==h, 'input')
        for direction in ['forward','reverse']:
            require(digest(root/direction/(n+'.json'))==freeze[n], 'drift')
        require(digest(oracle/'public'/n/'challenge.json')==public[n] and
                read(oracle/'truth.json')[n]==label, 'source drift')
        validate_sim(oracle,n,label)
        d = read(root/'forward'/(n+'.json'))
        require(not d.get('fallback'), 'missing binding')
        dataset, variant = label['set'], label['variant']
        pairs[dataset,label['pair']][variant] = (d['stream'],[p['priority'] for p in d['proofs']])
        count = groups[dataset+'/'+variant]
        count['samples'] += 1
        count['truncated'] += int(d['work']['truncated'])
        arms = d['arms']
        target = label['target']
        def spans(name):
            return set(map(tuple,arms[name]['spans']))
        def hit(items):
            return int(any(p=='unit.sv' and a<=target<=b for p,a,b in items))
        count['stream_hit'] += hit(d['stream'])
        novel = set(map(tuple,d['novel'])) - spans('base')
        added = novel & spans('full')
        cited = {(p.removeprefix('source/'),a,b) for q in arms['full']['replies'][:2]
                 for p,a,b in q['citations']}
        count['novel'] += len(novel)
        count['admitted'] += len(added)
        count['cited'] += len(added & cited)
        count['novel_target'] += hit(novel)
        count['novel_target_admitted'] += hit(added)
        count['novel_target_cited'] += hit(added & cited)
        results = {}
        for arm,r in arms.items():
            z = static(r,target,arm!='base')
            require(not z['citation_errors'] and r['replies'][0]['bytes']<=12000
                    and r['replies'][1]['bytes']<=16000, 'E5')
            for k in ('pool','two','top5','mrr'):
                count[arm+'_'+k] += z[k]
            results[arm] = z['two']
        count['gains'] += int(results['full'] and not results['matched'])
        count['losses'] += int(results['matched'] and not results['full'])
    for c in groups.values():
        for arm in ('base','matched','full'):
            c[arm+'_mrr'] = round(c[arm+'_mrr']/c['samples'],6)
    require(all(set(p)=={'plain','renamed'} for p in pairs.values()), 'unpaired')
    return dict(predictions=seal['predictions'], pairs=len(pairs),
                ordered_equal=sum(p['plain']==p['renamed'] for p in pairs.values()),groups=groups)


if __name__=='__main__':
    write(Path(sys.argv[3]),score(Path(sys.argv[1]), Path(sys.argv[2])))
