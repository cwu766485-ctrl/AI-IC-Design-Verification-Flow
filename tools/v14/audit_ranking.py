"""Read sealed outputs and independently reconstruct the static score bins and capacities."""
from collections import defaultdict
from math import fsum

from tools.v12.transfer.score import require
from tools.v14.admit import area
from tools.v14.fit import hit
from tools.v14.rank_infer import FEATURES, vector


def audit(d, model, target):
    base = d['p0']['spans']
    for arm, info in d['log'].items():
        if arm in ('A0','A1'):
            cap = [len(base)*6//5, len(area(base))*6//5]
        elif arm.startswith('A'):
            cap = [64,96]
        else:
            n = int(arm[4:])
            cap = [n,3*n//2]
        require(info['budget']==cap and info['retain']==(arm in ('A0','A2') or arm.startswith('keep')),
                'budget policy drift')
    # These registered inputs cite a monitor, never a DUT location.
    require(not d['strong'] and d['binding'], 'unexpected protection or missing monitor')
    require(model['features']==list(FEATURES) and not d['log']['A4']['fallback'], 'invalid model')
    bins = defaultdict(set)
    identical = defaultdict(set)
    for row in d['universe']:
        x = row['meta']['x']
        require(all(x[k]==0 for k in FEATURES[7:11]), 'dynamic leakage in static features')
        require(not x['uncertain'] or not (x['on_control'] or x['on_observed_bit']), 'uncertain proof')
        v = vector(x)
        score = round(fsum(w*f for w,f in zip(model['weights'],v,strict=True)),8)
        bins[score].add(tuple(row['span']))
        identical[v].add(tuple(row['span']))
    entries = d['log']['A4']['batches']
    require(len(entries)==len(bins), 'missing tie')
    for b,key in zip(entries,sorted(bins,reverse=True),strict=True):
        require(b['priority']==[-key] and set(map(tuple,b['spans']))==bins[key], 'score drift')
    if not d['dynamic']:
        require(d['arms']['A5']==d['arms']['A3'] and d['log']['A5']['fallback']=='NO_USABLE_WAVE',
                'missing wave changed the ranking')
    else:
        require(not d['log']['A5']['fallback'], 'ignored samples')
    # Same vector, same score. This is an optimistic top-k bound even if the entire
    # indistinguishable class were promoted ahead of all other candidates.
    same = [s for s in identical.values() if any(hit(k,target) for k in s)]
    return dict(min_equal_vector=min(map(len,same),default=0),
                equal_vector_fits=any(len(s)<=64 and len(area(s))<=96 for s in same),
                optimistic_strict5=any(len(s)<=5 for s in same))
