"""Frozen V1.9 control and two temporal policies, with per-arm trial accounting."""
from hashlib import sha256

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
from tools.v19.source import LIMIT, identity, symbols_preserved

from tools.v19.search import alternate, new_candidates, weave
from tools.v110 import state, events, capture

ARMS=('v19','state','temporal')


def extension(channels, arm, names):
    if arm=='v19':
        return []
    base=channels['state']
    # Fast paths are justified by transitions or repeated structural agreement.
    priority=[r for r in base if r['kind'].startswith(('phase-', 'peer-'))]
    other=[r for r in base if r not in priority]
    pools = [priority, channels['events']]
    if arm=='temporal':
        pools.append(channels['capture'])
    pools.append(other)
    out={}
    for row in weave(pools):
        edits = row['edits']
        require(1<=len(edits)<=8 and len({(e['file'],e['line']) for e in edits})==len(edits),
                'transaction binding')
        if symbols_preserved(edits,names):
            out.setdefault(identity(edits),row)
    return list(out.values())


def partition(old,novel,phase):
    # Protect the earliest old singletons and parameter/block transactions.
    # No access to another arm's outcomes, including whether it made a selection.
    quota=min(len(novel),max(8,16-len(old)))
    keep=old[:16-quota//2]
    if not phase:
        return keep,novel[:quota],[],novel[quota:]
    known={identity([r['edit']]) for r in keep} | {identity(r['edits']) for r in novel[:quota]}
    extra=[r for r in phase if identity(r['edits']) not in known]
    reserve=min(10,len(extra))
    head=keep[:max(8,min(len(keep),20-quota-reserve))]
    take=min(reserve, 24-len(head)-quota)
    other=[dict(kind=r['kind'],edits=[r['edit']]) for r in keep[len(head):]]
    return head,novel[:quota],extra[:take],list(weave([other,novel[quota:],extra[take:]]))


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
    problems={}
    try:
        channels,names=alternate(folder,case,trace)
    except (AttributeError, TypeError, IndexError, KeyError, OverflowError, RuntimeError) as exc:
        # Preserve baseline evidence but do not award any experimental successes.
        if not compare:
            raise
        channels,names={},{}
        issue=type(exc).__name__
    extra={}
    for name,fn in (('state',state.proposals), ('events',events.proposals), ('capture',capture.proposals)):
        try:
            extra[name]=fn(folder,case,trace)
            require(len(extra[name])<=LIMIT, 'phase limit')
        except (ValueError,AttributeError,TypeError,IndexError,KeyError,OverflowError,RuntimeError) as exc:
            if not compare:
                raise
            problems[name]=type(exc).__name__
            extra[name]=[]
    decisions,results,residuals={},{},{}
    for arm in ARMS if compare else ('temporal',):
        error=issue
        if arm!='v19':
            error=error or problems.get('state') or problems.get('events')
        if arm=='temporal':
            error=error or problems.get('capture')
        if error:
            decisions[arm]=dict(error=error)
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
        additions=new_candidates(channels,'blocks')
        forbidden=0
        old=[r for r in shortlist18 if symbols_preserved([r['edit']],names)]
        forbidden=len(shortlist18)-len(old)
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
        phase=extension(extra,arm,names)
        selected,primary,temporal,tail=partition(old,novel,phase)
        errors=[attempt([r['edit']],r['kind']) for r in selected]
        for r in primary+temporal:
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
        for r in tail:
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
                generation={k:len(v) for k,v in (channels | extra).items()},
                inventory=extra, problems=problems,
                prior=len(merged),proxy=dict(status=proxy.status,single=singles_cost,
                    fit=proxy.baselines,invalid=proxy.invalid),
                simulations=1+sum(r['simulations'] for r in results.values()))
