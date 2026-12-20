"""Public only. Fixed P0 with independently budgeted structural slices."""
from itertools import groupby
from runtime.localization.ranking_forensics import key
from runtime.v12.pool import lines
from tools.v12.transfer.localize import priorities, walk, checker_binding, localize, recover
from tools.v12.transfer.predict import deliver


def seeds(debug, wait, event):
    strong = [r['signal'] for r in debug.seed_records if r['group']=='assertion']
    return list(dict.fromkeys(strong+[wait]+([event] if event else [])+debug.seeds))[:min(24,debug.config.get('seed_limit',24))]


def extract(graph, roots, support):
    """One total work allowance across roots. Keep only proof-compatible spans."""
    work = dict(edges=0,nodes=0,truncated=False)
    spans = {}
    for root in roots:
        paths, stats = walk(graph,root,forward=False,max_nodes=1200-work['nodes'],max_edges=6000-work['edges'])
        for field in ('nodes','edges'):
            work[field] += stats[field]
        work['truncated'] |= stats['truncated']
        for eid,path in paths.items():
            edge=graph.edges[eid]
            if edge.get('assignment') is None:
                continue
            a=graph.constructs[edge['assignment']]
            locs=[a['source']]+[g['source'] for g in a['guards'] if any(n==edge['source'] for n,_ in g['reads'])]
            for loc in filter(None,locs):
                spans.setdefault(key(loc),dict(root=root,path=path,edge=edge,direction='backward'))
    # A stand-alone slice may not infer support from mere proximity.
    return spans,{k:support[k] for k in spans if k in support},work


def admission(graph, proof):
    e=graph.edges[proof['backward'][-1]]
    controlled=e['kind']=='CONTROL' or (e.get('assignment') is not None and graph.constructs[e['assignment']]['guards'])
    direct=(len(proof['backward'])==1 and controlled) or (len(proof['backward'])>1 and graph.nodes[e['target']].get('register'))
    return (not direct, not bool(proof['forward']),len(proof['backward']),proof['priority'])


def rank(debug,base,graph,binding,support,new, *, structural=False):
    observed,request,citation=binding
    pool={key(r):r for r in base}
    covered=lines(base)
    cap,limit=len(base)*6//5,len(covered)*6//5
    def order_key(k):
        if structural:
            return support[k]["priority"]
        return admission(graph,support[k]) if new else (support[k]['priority'],k)
    rejected=[]
    pending=sorted((k for k in support if k not in pool),key=lambda k:(order_key(k),k))
    for _,group in groupby(pending,key=order_key):
        batch=list(group)
        extra={(p,i) for p,l,h in batch for i in range(l,h+1)}-covered
        if len(pool)+len(batch)>cap or len(covered)+len(extra)>limit:
            rejected.append(batch)
            continue
        covered.update(extra)
        for k in batch:
            path,lo,hi=k
            proof=support[k]
            pool[k]=dict(path=path,start_line=lo,end_line=hi,score=0.0,kinds=[proof['kind']],
                         signals=[proof['source'],proof['target']],reasons=['checker-directed AST path'])
    order = sorted((k for k in pool if k in support), key=lambda k: support[k]["priority"])
    groups, result = [], []
    for priority, members in groupby(order, key=lambda k: support[k]["priority"]):
        keys = list(members)
        bounds = [len(result) + 1, len(result) + len(keys)]
        for k in keys:
            groups.append(dict(span=k, bounds=bounds, **support[k]))
            trace = {"basis": "STATIC_HYPOTHESIS", "event_id": debug.failure["event_id"],
                     "evidence_id": citation, "signal": observed, "uncertain": True}
            features = dict(pool[k].get("ranking_features", {}))
            features["traces"] = {**features.get("traces", {}), "static": trace}
            result.append({**pool[k], "rank": len(result) + 1, "ranking_features": features})
    for k, row in pool.items():
        if k not in support:
            result.append({**row, "rank": len(result) + 1})
    return result, dict(groups=groups,rejected=rejected)


def run(debug, strict=False, repair=False):
    base=debug.ranking
    shared=[i for i in debug.candidates if i['kind']!='RTL']
    graph=recover(debug)
    old,old_audit=localize(debug,base,graph)
    binding=checker_binding(debug) if not debug.wave else None
    detail={}
    if strict and not debug.wave:
        from tools.v13.monitor import bind
        binding,detail=bind(debug)
    if debug.wave:
        old,old_audit=base,dict(groups=[])
    result={}
    def add(name,rows,audit):
        if not set(map(key,base))<=set(map(key,rows)) or len(rows)>len(base)*6//5 or len(lines(rows))>len(lines(base))*6//5:
            raise ValueError('P0 or budget')
        result[name]=deliver(debug,rows,shared,audit)
    add('C0',base,dict(groups=[]))
    add('C1',old,old_audit)
    if not binding:
        for name in ['C2','C3','C4','M1','M2','post','null']:
            add(name,base,dict(groups=[]))
            if result[name]!=result['C0']:
                raise ValueError('fallback drift')
        return dict(arms=result,unbound=True)
    wait,event,citation=binding
    debug.store.resolve(citation)
    if repair:
        from tools.v13.structure import supplement
        detail['recovered']=supplement(graph)
    support,audit=priorities(graph,wait,event)
    t0=debug.seeds
    t1=seeds(debug,wait,event)
    slices=[]
    for roots in (t0,t1):
        raw,approved,work=extract(graph,roots,support)
        slices.append(dict(roots=roots,work=work,spans=list(raw),proofs=list(raw.values()),approved=list(approved)))
    original=debug.slices
    try:
        debug.seeds,debug.slices=t1,slices[1]['proofs']
        null,na=localize(debug,base,graph)
    finally:
        debug.seeds,debug.slices=t0,original
    if not repair and (null!=old or na!=old_audit):
        raise ValueError('null control drift')
    add('null',null,na)
    if not repair and result['null']!=result['C1']:
        raise ValueError('null delivery drift')
    for name,i,new in [('post',None,False),('C2',None,True),('M1',0,False),('M2',0,True),('C3',1,False),('C4',1,True)]:
        union=dict(support)
        if i is not None:
            union.update({k:support[k] for k in slices[i]['approved']})
        rows,meta=rank(debug,base,graph,binding,union,new)
        add(name,rows,meta)
    writes=[a for a in graph.constructs if a['kind']=='ASSIGNMENT']
    return dict(arms=result,wait=wait,event=event,detail=detail,slices=slices,work=audit,
                lost_seeds=[s for s in t0 if s not in t1],support=list(support),
                assignments=[a['source'] for a in writes if a['source']],
                edges=[e for e in graph.edges if e.get('location')],base_lines=len(lines(base)),
                base_nodes=sum(len(s['nodes']) for s in original),base_edges=sum(len(s['edges']) for s in original))
