"""Constrained transaction search. Every successful hypothesis needs real simulation."""
from hashlib import sha256
from itertools import zip_longest

from tools.v14r2.isolation import read
from tools.v14r2.spectrum import encoded, require
from tools.v14r5.packet import packet
from tools.v161.edits import portfolios
from tools.v17.links import links
from tools.v17.repair import choose, error_bits, plans, trial
from tools.v17.vocabulary import expansions, ordered
from tools.v18 import generate, routing
from tools.v18.estimate import Estimates
from tools.v18.search import interleave, shortlist
from tools.v19 import blocks, bounds, gates, params, geometry
from tools.v19.source import LIMIT, identity, symbols_preserved

ARMS=('v18','symbolic','blocks')


def weave(channels):
    for group in zip_longest(*channels):
        yield from (r for r in group if r)


def alternate(folder,case,trace):
    endpoints,names=bounds.generate(folder,case)
    channels=dict(parameters=params.proposals(folder,case), bounds=endpoints, geometry=geometry.proposals(folder,case),
                  blocks=blocks.proposals(folder,case), qualifiers=gates.proposals(folder,case,trace))
    require(all(len(v)<=LIMIT for v in channels.values()),'generator limit')
    return channels,names


def new_candidates(channels,arm):
    if arm=='v18':
        return []
    names=['parameters','bounds','geometry']
    if arm=='blocks':
        names=['qualifiers','blocks',*names]
    proposals={}
    for row in weave([channels[k] for k in names]):
        edits=row['edits']
        require(1<=len(edits)<=8 and len({(e['file'],e['line']) for e in edits})==len(edits),
                'transaction binding')
        proposals.setdefault(identity(edits),row)
    return list(proposals.values())


def run(folder,trace,*,compare=False):
    seal=packet(folder)
    require(trace['inputs']==seal,'input drift')
    case=read(folder/'case.json')
    expected,width=case['expected'],trace['width']
    initial=error_bits(trace['values'],expected,width)
    require(initial,'original passes')
    graph=links(folder,trace)
    prior,_=portfolios(folder,trace)
    original=ordered(prior,expansions(folder,case),graph)
    merged=interleave(original,generate.proposals(folder,case)+routing.proposals(folder,case),graph)
    proxy=Estimates(folder,case,trace)
    goal=error_bits(trace['values'][:48],expected[:48],width)
    shortlist18=shortlist(merged,proxy,goal)
    singles_cost=proxy.count
    issue=None
    try:
        channels,names=alternate(folder,case,trace)
    except (AttributeError, TypeError, IndexError, KeyError, OverflowError, RuntimeError) as exc:
        # Preserve baseline evidence but do not award any experimental successes.
        if not compare:
            raise
        channels,names={},{}
        issue=type(exc).__name__
    decisions,results,residuals={},{},{}
    for arm in ARMS if compare else ('blocks',):
        if issue and arm!='v18':
            decisions[arm]=dict(error=issue)
            continue
        tried=[]
        kinds={}
        duplicates=set()
        pair_start=proxy.count
        def attempt(edits,kind):
            signature=identity(edits)
            require(signature not in duplicates,'duplicate proposal')
            duplicates.add(signature)
            h=sha256(encoded(edits)).hexdigest()
            if h not in results:
                row=[dict(edit=e,kind=kind) for e in edits]
                report,err=trial(folder,row,expected,width)
                results[h]=dict(report,edits=edits)
                residuals[h]=err
            tried.append(h)
            kinds[h]=kind
            return residuals[h]

        # Preserve V1.8's exact fixed shortlist when no new rewrite applies.
        additions=new_candidates(channels,arm)
        forbidden=0
        if arm=='v18':
            old=shortlist18
        else:
            old=[]
            for r in shortlist18:
                if symbols_preserved([r['edit']],names):
                    old.append(r)
                else:
                    forbidden+=1
        # Reserve a bounded part of the old budget, then use residuals only from
        # that arm. No decision reads another arm's unattempted outcomes.
        novel=[]
        for row in additions:
            if not row['kind'].startswith('param-') and not symbols_preserved(row['edits'],names):
                continue
            novel.append(row)
        # Reserve shared entries once, before clipping the legacy list.
        common={identity(r['edits']) for r in novel}
        old=sorted(old,key=lambda r:identity([r['edit']]) not in common)
        old_keys={identity([r['edit']]) for r in old}
        novel=[r for r in novel if identity(r['edits']) not in old_keys]
        quota=min(len(novel),max(8,16-len(old)))
        selected=old[:16-quota//2]
        errors=[attempt([r['edit']],r['kind']) for r in selected]
        for r in novel[:quota]:
            attempt(r['edits'],r['kind'])
        pairs=plans(selected,graph,errors,initial,True)
        if proxy.status=='MATCHED':
            def metric(pair):
                i,j=pair
                err=proxy.score([selected[i],selected[j]])
                return err is None,err.bit_count() if err is not None else 0
            pairs=sorted(pairs[:64],key=metric)
        for i,j in pairs[:8]:
            if len(tried)>=24:
                break
            edits=[selected[i]['edit'],selected[j]['edit']]
            if identity(edits) not in duplicates:
                attempt(edits,'pair')
        if arm!='v18':
            for r in novel[quota:]:
                if len(tried)>=24:
                    break
                if identity(r['edits']) not in duplicates:
                    attempt(r['edits'],r['kind'])
        require(len(tried)==len(set(tried))<=24 and proxy.count-pair_start<=64,'budget')
        verdict=choose(tried,results)
        decisions[arm]=dict(attempts=tried,kinds=kinds,blocked=forbidden,
                            proxy_pairs=proxy.count-pair_start,**verdict)
    require(packet(folder)==seal and singles_cost<=192,'source or proxy drift')
    return dict(inputs=seal, decisions=decisions,results=results,
                generation={k:len(v) for k,v in channels.items()},
                prior=len(merged),proxy=dict(status=proxy.status,single=singles_cost,
                    fit=proxy.baselines,invalid=proxy.invalid),
                simulations=1+sum(r['simulations'] for r in results.values()))
