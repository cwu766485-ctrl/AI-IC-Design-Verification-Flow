"""Single-clock replication at two prespecified budgets, with per-arm trial accounting."""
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

from tools.v110 import align
from tools.v110.search import partition
from tools.v110.replica import updates

ARMS=('legacy24','rebuild24','legacy192','rebuild192')


def extension(extra,names):
    order=('align','predicates','redundant','retire','parameters',
           'capture','state','events','boundary','progress')
    proposals={}
    for row in weave([extra[v] for v in order]):
        if row['kind'].startswith('param-') or symbols_preserved(row['edits'],names):
            proposals.setdefault(identity(row['edits']),row)
    return list(proposals.values())


def run(folder,trace,*,compare=False,cap=192,phase_hook=None,trial_fn=None):
    require(cap in (24,192) and (not compare or cap==192),'unsupported trial budget')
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
    try:
        extra=updates.channels(folder,case)
        require(all(len(v)<=LIMIT for v in extra.values()),'updates limit')
    except (ValueError,AttributeError,TypeError,IndexError,KeyError,OverflowError,RuntimeError) as exc:
        if not compare:
            raise
        extra={}
        problems['updates']=type(exc).__name__
    for name,fn in (('align',align.proposals),('state',state.proposals), ('events',events.proposals), ('capture',capture.proposals)):
        try:
            extra[name]=fn(folder,case,trace)
            require(len(extra[name])<=LIMIT, 'phase limit')
        except (ValueError,AttributeError,TypeError,IndexError,KeyError,OverflowError,RuntimeError) as exc:
            if not compare:
                raise
            problems[name]=type(exc).__name__
            extra[name]=[]
    decisions,results,residuals={},{},{}
    for arm in (('legacy','rebuild') if compare else ('rebuild',)):
        error=issue or (next(iter(problems.values()),None) if arm=='rebuild' else None)
        if error:
            for cap in (24,192):
                decisions[arm+str(cap)]=dict(error=error)
            continue
        tried=[]
        kinds={}
        duplicates=set()
        pair_start=proxy.count
        def attempt(edits,kind):
            signature=identity(edits)
            if signature in duplicates:
                return None
            require(1<=len(edits)<=8 and len({(e['file'],e['line']) for e in edits})==len(edits),
                    'transaction scope')
            duplicates.add(signature)
            h=sha256(encoded(edits)).hexdigest()
            if h not in results:
                row=[dict(edit=e,kind=kind) for e in edits]
                report,err=(trial_fn or trial)(folder,row,expected,width)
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
        phase=extension(extra,names) if arm=='rebuild' else []
        if phase_hook is not None:
            phase=phase_hook(phase,names)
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
        def finish(cap):
            require(len(tried)==len(set(tried))<=cap and proxy.count-pair_start<=64,'budget')
            decisions[arm+str(cap)]=dict(attempts=list(tried),kinds=dict(kinds),blocked=forbidden,
                proxy_pairs=proxy.count-pair_start,**choose(tried,results))
        finish(24)
        if cap==24:
            continue
        # Both arms spend up to 48 slots on disjoint single-site hypotheses
        # ranked by the residuals of that arm alone.
        remaining=[dict(kind=r['kind'],edits=[r['edit']]) for r in merged
                   if symbols_preserved([r['edit']],names)]
        queues=[remaining,novel]
        if phase:
            queues.extend([phase[::2],phase[1::2]])
        pool=iter(weave(queues))
        while len(tried)<144 and (row:=next(pool,None)) is not None:
            attempt(row['edits'],row['kind'])
        keys=[h for h in tried if len(results[h]['edits'])==1 and residuals[h]]
        singles=[dict(edit=results[h]['edits'][0]) for h in keys]
        pairs=plans(singles,graph,[residuals[h] for h in keys],initial,True)
        for i,j in pairs[:48]:
            if len(tried)>=192:
                break
            attempt([singles[i]['edit'],singles[j]['edit']],'residual-pair')
        while len(tried)<192 and (row:=next(pool,None)) is not None:
            attempt(row['edits'],row['kind'])
        finish(192)
    require(packet(folder)==seal and singles_cost<=192,'source or proxy drift')
    return dict(inputs=seal, decisions=decisions,results=results,
                generation={k:len(v) for k,v in (channels | extra).items()},
                inventory=extra, problems=problems,
                prior=len(merged),proxy=dict(status=proxy.status,single=singles_cost,
                    fit=proxy.baselines,invalid=proxy.invalid),
                simulations=1+sum(r['simulations'] for r in results.values()))
