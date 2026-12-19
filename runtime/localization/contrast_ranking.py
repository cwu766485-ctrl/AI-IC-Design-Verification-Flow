"""One-failure stable reranker. Only accepts validated public records.
No reference labels, no design names, no simulation, no network.
This kernel cannot establish that its upstream event mappings are correct.
"""
from collections import Counter
import math

def key(row):
    k = row['path'],row['start_line'],row['end_line']
    if not isinstance(k[0],str) or not k[0] or not all(type(i) is int for i in k[1:]) or not 1<=k[1]<=k[2]:
        raise ValueError('invalid original source span')
    return k

def checked_order(rows):
    keys = [key(r) for r in rows]
    if not keys or len(keys)!=len(set(keys)):
        raise ValueError('empty or duplicate spans')
    if any(r.get('rank')!=i for i,r in enumerate(rows,1)):
        raise ValueError('inconsistent rank')
    return keys

def present(x):
    return isinstance(x,str) and bool(x.strip())

def select_cohort(records):
    # One public failure, and a common denominator of distinct passing transactions.
    if not records:
        return None,[]
    identifiers=[w['uid'] for w in records]
    if not all(map(present,identifiers)) or len(set(identifiers))!=len(identifiers):
        raise ValueError('invalid or reused witness uid')
    valid=[w for w in records if w.get('validated') is True and present(w.get('evidence_id'))
           and present(w.get('obligation')) and present(w.get('context'))]
    failures=[w for w in valid if w['outcome']=='FAIL_PUBLIC']
    if len(failures)!=1:
        return None,[]
    f=failures[0]
    p=[w for w in valid if w['outcome']=='PASS_PUBLIC' and
       (w['obligation'],w['context'])==(f['obligation'],f['context'])]
    return f,sorted(w['uid'] for w in p)

def assess(event, fail, passes):
    # Missing bits and missing samples never count as absence. Values must be bool.
    if fail is None or event.get('failure_id')!=fail['uid']:
        return 'NO_UNIQUE_FAILURE',None
    if event.get('role') not in {'WRITE','GUARD','MISSING_UPDATE','SELECT'}:
        return 'ROLE_UNSUPPORTED',None
    flags=('binding_ok','timing_ok','known','path_ok','epoch_ok','obligation_ok')
    if not all(event.get(x) is True for x in flags) or not present(event.get('evidence_id')):
        return 'UNVERIFIED',None
    if event.get('role')=='MISSING_UPDATE' and not present(event.get('required_update_ref')):
        return 'UPDATE_NOT_REQUIRED',None
    occ=event.get('occurrence',{})
    if occ.get(fail['uid']) is not True:
        return 'FAIL_EVENT_NOT_OBSERVED',None
    # Independent local contract, not mere proximity to an observed failing output.
    if (event.get('local_violation') is True and present(event.get('local_contract_ref'))
            and event.get('preconditions_proved') is True):
        return 'LOCAL',(2,0)
    if len(passes)<2:
        return 'TOO_FEW_PASSES',None
    if any(type(occ.get(u)) is not bool for u in passes):
        return 'UNKNOWN_PASS_EVENT',None
    ep=sum(occ[u] for u in passes)
    if ep==len(passes):
        return 'NON_DISCRIMINATING',None
    return 'CONTRAST',(1,-ep)

def rerank(suite, witnesses, events):
    """Return an order of exact span IDs and a sidecar for local audit only.
    suite is compatible with phase16l taskNN.json['rankings'].
    """
    base=checked_order(suite['single_temporal'])
    pool=set(checked_order(suite['R5']))
    if pool!=set(base):
        raise ValueError('frozen pool mismatch')
    f,ps=select_cohort(witnesses)
    support={}
    reasons=Counter()
    for e in events:
        k=key(e)
        if k not in pool:
            raise ValueError('outside frozen pool')
        reason,level=assess(e,f,ps)
        reasons[reason]+=1
        if level is None:
            continue
        prev=support.get(k)
        if prev is None or level>prev[0] or (level==prev[0] and e['evidence_id']<prev[1]):
            support[k]=(level,e['evidence_id'])
    # Move only complete evidence ties that fit into five slots. No cherry-picking.
    tiers={}
    for k in base:
        if k in support:
            tiers.setdefault(support[k][0],[]).append(k)
    prefix=[]
    for level in sorted(tiers,reverse=True):
        if len(prefix)+len(tiers[level])>5:
            break
        prefix.extend(tiers[level])
    moved=set(prefix)
    order=prefix+[k for k in base if k not in moved]
    audit=[]
    for k in base:
        if k in support:
            (tier,neg_ep),eid=support[k]
            audit.append(dict(path=k[0],start_line=k[1],end_line=k[2],
                              evidence_id=eid,tier='LOCAL' if tier==2 else 'CONTRAST',
                              ochiai=None if tier==2 else 1/math.sqrt(1-neg_ep),
                              selected=k in moved))
    return dict(order=order,eligible=audit,pass_count=len(ps),
                unique_failure=f is not None,reason_counts=dict(sorted(reasons.items())),
                prefix_size=len(prefix),same_as_base=order==base)
