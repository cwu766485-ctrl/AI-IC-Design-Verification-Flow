"""Name-blind one-step probe selection. Never read a design's reference implementation."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import json
import math
from pathlib import Path
from random import Random
import struct

def require(ok, message):
    if not ok:
        raise ValueError(message)


ARTIFACTS = Path(__file__).resolve().parents[2]/'docs/v1.6'
FEATURES = ('near_output','is_output','fanin','fanout','feedback','guard','known',
            'distinct','activity','fail_activity','pass_activity','nonzero','at_failure',
            'first_change','same_as_result','different_from_result','mask_overlap',
            'event_information','clustered','window_density','window_fail','window_changes',
            'window_known','window_unique')
STRATEGIES = ('fixed','random','information','learned')


@dataclass(frozen=True)
class Action:
    signal: str
    at: tuple
    features: tuple


def information(events, failures):
    """Mutual information (bits) between a binary event and checker failure."""
    counts = Counter(zip(events, failures, strict=True))
    left, right = Counter(events), Counter(failures)
    n = len(events)
    return sum(c/n*math.log2(c*n/(left[k]*right[v])) for (k,v),c in sorted(counts.items()))


def options(case, trace):
    actual, expected = trace['values'], case['expected']
    require(len(actual)==len(trace['probes'])==len(expected)>0, 'invalid observation length')
    fail = [x != y for x,y in zip(actual, expected, strict=True)]
    bad = [i for i,v in enumerate(fail) if v]
    if not bad:
        return []
    first, n = bad[0], len(fail)
    recent = tuple(range(max(0,first-7),first+1))
    # Same cost ceiling. Spread the second request over distinct failure checkpoints.
    diverse = tuple(bad[k*(len(bad)-1)//max(1,min(8,len(bad))-1)] for k in range(min(8,len(bad))))
    ins, outs, guards = defaultdict(set), defaultdict(set), set()
    for d in trace['dependencies']:
        src, dst = d['signal'], d['target']
        ins[dst].add(src)
        outs[src].add(dst)
        if d['priority'][2]:
            guards.add(src)
    distance = dict.fromkeys(case.get('outputs',[case['observe']]),0)
    queue = deque(distance)
    while queue:
        node = queue.popleft()
        for key in ins[node]:
            if key not in distance:
                distance[key] = distance[node]+1
                queue.append(key)
    choices = []
    for key in trace['probes'][0]:
        if not (ins[key] or outs[key]):
            continue
        v = [row[key] for row in trace['probes']]
        known = [x for x in v if x is not None]
        if not known:
            continue
        changed = [bool(i and x is not None and v[i-1] is not None and x != v[i-1])
                   for i,x in enumerate(v)]
        active = [bool(x) for x in v]
        event_info = max(information(changed,fail),information(active,fail))
        def rate(indices, prop):
            return sum(bool(prop[i]) for i in indices)/max(1,len(indices))
        same = sum(x == y for x,y in zip(v,actual))/n
        mismatch = sum(v[i] is not None and v[i] != actual[i] for i in bad)/len(bad)
        overlap = sum(v[i] is not None and bool(v[i] & (actual[i]^expected[i])) for i in bad)/len(bad)
        common = (1/(1+distance[key]) if key in distance else 0, int(distance.get(key)==0),
                  min(len(ins[key]),16)/16, min(len(outs[key]),16)/16,
                  int(key in ins[key]), int(key in guards),len(known)/n,
                  len(set(known))/len(known),sum(changed)/n,rate(bad,changed),
                  (sum(changed)-sum(changed[i] for i in bad))/max(1,n-len(bad)),
                  sum(active)/len(known),rate(bad,active),int(changed[first]),same,mismatch,
                  overlap,event_info)
        for kind,idx in enumerate((recent, diverse)):
            if kind and recent==diverse:
                continue
            window = [v[i] for i in idx if v[i] is not None]
            if window:
                f = common + (int(kind==0),len(idx)/(idx[-1]-idx[0]+1),rate(idx,fail),
                              rate(idx,changed),len(window)/len(idx),len(set(window))/len(window))
                choices.append(Action(key,idx,f))
    return choices


def load_model(path=None):
    path = path or ARTIFACTS/'policy.json'
    model = json.loads(path.read_bytes())
    require(model['features']==list(FEATURES) and model['format']=='v16-gbr-1','model schema')
    return model


def prediction(model, features):
    """Pure Python inference. Match the training backend's float32 split precision."""
    x = struct.unpack('!%df'%len(features),struct.pack('!%df'%len(features),*features))
    value = model['base']
    for tree in model['trees']:
        node = tree
        while isinstance(node,list):
            j,threshold,left,right = node
            node = left if x[j]<=threshold else right
        value += model['rate']*node
    require(math.isfinite(value),'invalid prediction')
    return value


def choose(choices, strategy, model=None, rng=None):
    require(strategy in STRATEGIES,'unknown policy')
    if not choices:
        return None
    if strategy=='random':
        return (rng or Random(16)).choice(choices)
    def score(a):
        x=a.features
        if strategy=='learned':
            return prediction(model,x)
        if strategy=='information':
            return x[17],x[20]
        # Nearest non-output node, with a recent window. Do not compare identifier strings.
        return 1-x[1],x[0],x[18]
    return max(choices,key=score)
