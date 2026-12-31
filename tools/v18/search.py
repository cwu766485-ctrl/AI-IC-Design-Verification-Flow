"""Three policies with a fixed external attempt budget and separate proxy accounting."""
from collections import Counter
from hashlib import sha256
import time

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import require, encoded
from tools.v14r5.packet import packet
from tools.v161.edits import portfolios
from tools.v17.links import links
from tools.v17.vocabulary import expansions, ordered, site
from tools.v17.repair import choose, error_bits, plans, trial
from tools.v18 import generate, routing
from tools.v18.estimate import Estimates

ARMS = ('v17','expanded','guided')
CLASSES = ('guard','state','route')


def key(row):
    return (*site(row),row['edit']['after'])


def interleave(original, additions, graph):
    # Half the initial slots preserve prior coverage. Rotate the three new channels.
    queues = [iter(original)]
    for kind in CLASSES:
        items = [r for r in additions if r['kind'].startswith(kind+'-')]
        queues.append(iter(ordered([],items,graph)))
    seen, out = set(), []
    while True:
        previous = len(out)
        for idx in (0,1,0,2,0,3):
            for row in queues[idx]:
                if key(row) not in seen:
                    seen.add(key(row))
                    out.append(row)
                    break
        if len(out)==previous:
            return out


def shortlist(rows, proxy, initial):
    if proxy.status!='MATCHED':
        return rows[:16]
    estimates = [proxy.score([r]) for r in rows[:192]]
    # One slot per distinct estimated residual before alternate spellings.
    seen, rank = Counter(), []
    for i,err in enumerate(estimates):
        delta = None if err is None else err.bit_count()-initial.bit_count()
        rank.append(((err is None,seen[err],delta if delta is not None else 0,i),rows[i]))
        seen[err]+=1
    return [r for _,r in sorted(rank,key=lambda x:x[0])[:16]]


def run(folder, trace, *, compare=True):
    start = time.monotonic()
    seal = packet(folder)
    require(seal==trace['inputs'],'trace source drift')
    case = read(folder/'case.json')
    expected, width = case['expected'], trace['width']
    initial = error_bits(trace['values'],expected,width)
    require(initial,'original already passes')
    graph = links(folder,trace)
    prior,_ = portfolios(folder,trace)
    old = ordered(prior,expansions(folder,case),graph)
    additions = generate.proposals(folder,case)+routing.proposals(folder,case)
    counts = Counter(r['kind'].split('-')[0] for r in additions)
    require(set(counts)<=set(CLASSES) and all(n<=500 for n in counts.values()),'generation cap')
    merged = interleave(old,additions,graph)
    require({key(r) for r in old} <= {key(r) for r in merged},'dropped proposal')
    proxy = Estimates(folder,case,trace)
    goal = error_bits(trace['values'][:48],expected[:48],width)
    decisions, cache, errors = {}, {}, {}
    singles_probed = 0
    for arm in ARMS if compare else ('guided',):
        selected = (old[:16] if arm=='v17' else merged[:16] if arm=='expanded'
                    else shortlist(merged,proxy,goal))
        if arm=='guided':
            singles_probed = proxy.count
        tried = []

        def attempt(rows):
            edits = [r['edit'] for r in rows]
            h = sha256(encoded(edits)).hexdigest()
            if h not in cache:
                receipt,errors[h] = trial(folder,rows,expected,width)
                cache[h] = dict(receipt,edits=edits,kinds=[r['kind'] for r in rows])
            tried.append(h)
            return errors[h]

        observed = [attempt([r]) for r in selected]
        pairs = plans(selected,graph,observed,initial,True)
        if arm=='guided' and proxy.status=='MATCHED':
            def metric(pair):
                i,j = pair
                err = proxy.score([selected[i],selected[j]])
                return (err is None,err.bit_count() if err is not None else 0)
            pairs = sorted(pairs[:64],key=metric)
        for i,j in pairs[:8]:
            attempt([selected[i],selected[j]])
        require(len(tried)==len(set(tried))<=24,'attempt cap')
        decisions[arm] = dict(attempts=tried,**choose(tried,cache))
    require(packet(folder)==seal,'source drift')
    return dict(inputs=seal,decisions=decisions,results=cache,
                vocabulary=dict(v17=old,**{k:[e for e in additions if e['kind'].startswith(k+'-')]
                                             for k in CLASSES}),
                pool=len(merged),counts=dict(counts),
                proxy=dict(status=proxy.status,baseline_checks=proxy.baselines,
                           single=singles_probed,pairs=proxy.count-singles_probed,
                           invalid=proxy.invalid,checkpoints=len(proxy.pins)),
                simulations=1+sum(r['simulations'] for r in cache.values()),
                elapsed=time.monotonic()-start)
