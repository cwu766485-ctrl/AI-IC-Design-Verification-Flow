"""One-way fit -> freeze -> evaluation pipeline. The fit worker only receives numeric training rows."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from time import monotonic

from tools.v16.policy import ARTIFACTS, FEATURES, STRATEGIES, choose, load_model, options, prediction, require

MANIFEST = 'de013ac47c2c933a2b8434641ed088362318b6c8acfa742a3a30adbaf67af172'


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    with path.open('x') as f:
        json.dump(obj, f, sort_keys=True, allow_nan=False, separators=(',', ':'))


def manifest(root):
    path=root/'manifest.json'
    require(digest(path)==MANIFEST, 'unexpected corpus')
    split=ARTIFACTS/'corpus_split.json'
    rows=read(path)
    require(rows['split_sha']==digest(split)==read(ARTIFACTS/'protocol.json')['corpus_split_sha256'],'split drift')
    parts=read(split)
    owner={f:k for k,row in parts.items() for f in row}
    require(len(owner)==sum(map(len,parts.values()))==30,'family overlap')
    counts=Counter((s['family'],s['variant']) for s in rows['samples'])
    require(all(counts[f,v]==34 for f in owner for v in ('named','anonymous')),'family size')
    pairs=defaultdict(set)
    for s in rows['samples']:
        pairs[s['pair']].add((s['family'],s['variant']))
    require(len(pairs)==1020 and all(len(v)==2 and len({f for f,_ in v})==1 for v in pairs.values()),
            'pair leakage')
    return rows['samples'],owner


def record(root,s,role):
    p=root/role/(s['id']+'.json')
    require(not p.is_symlink() and digest(p)==s[role+'_sha'],'record hash mismatch')
    return read(p)


def hit(action,oracle):
    return int(bool(action and action.signal==oracle['target'] and set(action.at).intersection(oracle['changed'])))


def export(root,out):
    samples,owner=manifest(root)
    out.mkdir(parents=True,mode=0o700)
    training=[]
    with (out/'actions.jsonl').open('x') as sink:
        for s in samples:
            if owner[s['family']]!='train' or s['variant']!='named':
                continue
            obj=record(root,s,'public')
            choices=options(obj['case'],obj['trace'])
            oracle=record(root,s,'oracle')
            for action in choices:
                sink.write(json.dumps([action.features,hit(action,oracle),1/len(choices)])+'\n')
            training.append(s['id'])
    require(len(training)==612,'training set changed')
    save(out/'training.json',dict(manifest=MANIFEST,samples=training,actions_sha=digest(out/'actions.jsonl')))


def fit(dataset,out):
    import sklearn
    import numpy as np
    from sklearn.ensemble import GradientBoostingRegressor
    start=monotonic()
    out.mkdir(mode=0o700,parents=True)
    require(digest(dataset)=='7dadf10b4aa0b36a433acb5e683f16a2f0980a3ce81d6924b8a2d3147f84b113',
            'unregistered training vectors')
    rows=list(map(json.loads,dataset.read_text().splitlines()))
    xs,y,w=map(np.array,zip(*rows))
    require(xs.shape==(len(rows),len(FEATURES)) and set(y)=={0,1}, 'training format')
    reg=GradientBoostingRegressor(n_estimators=48,max_depth=3,min_samples_leaf=32,
                                  learning_rate=.07,random_state=1601)
    reg.fit(xs,y,sample_weight=w)
    def pack(t,j=0):
        if t.children_left[j]==-1:
            return float(t.value[j,0,0])
        return [int(t.feature[j]),float(t.threshold[j]),pack(t,t.children_left[j]),pack(t,t.children_right[j])]
    model=dict(format='v16-gbr-1',features=FEATURES,base=float(reg.init_.constant_[0,0]),
               trees=[pack(t.tree_) for t, in reg.estimators_],rate=reg.learning_rate)
    save(out/'policy.json',model)
    restored=load_model(out/'policy.json')
    err=max(abs(a-b) for a,b in zip(reg.predict(xs),map(lambda x:prediction(restored,x),xs),strict=True))
    require(err<1e-10,'export changed predictions')
    save(out/'training_receipt.json',dict(input_sha=digest(dataset),seconds=monotonic()-start,
         actions=len(rows),positive=int(sum(y)),train_faults=612,train_families=18,backend=sklearn.__version__,
         numpy=np.__version__,trees=48,max_depth=3,min_leaf=32,seed=1601,export_max_error=err,
         model_sha=digest(out/'policy.json'),manifest=MANIFEST,features=FEATURES))


def evaluate(root,model_file,out):
    out.mkdir(mode=0o700,parents=True)
    receipt=read(model_file.with_name('training_receipt.json'))
    require(digest(model_file)==receipt['model_sha'] and receipt['manifest']==MANIFEST,'weights changed')
    model=load_model(model_file)
    samples,owner=manifest(root)
    rng=Random(1616)
    stats=defaultdict(Counter)
    pair_predictions={}
    rows=[]
    with (out/'actions.jsonl').open('x') as log:
        for s in samples:
            split=owner[s['family']]
            if split=='train':
                continue
            obj=record(root,s,'public')
            choices=options(obj['case'],obj['trace'])
            # Use identical randomness for each presentation of a pair.
            if s['variant']=='named':
                state=rng.getstate()
            else:
                rng.setstate(state)
            decisions={p:choose(choices,p,model,rng) for p in STRATEGIES}
            keys=[choices.index(a) if a else -1 for a in decisions.values()]
            if s['variant']=='anonymous':
                require(keys==pair_predictions[s['pair']], 'renaming affected decisions')
            else:
                pair_predictions[s['pair']]=keys
            oracle=record(root,s,'oracle')
            hits={p:hit(a,oracle) for p,a in decisions.items()}
            hits['reachable']=int(any(hit(a,oracle) for a in choices))
            for a in choices:
                log.write(json.dumps([s['id'],a.features,hit(a,oracle)])+'\n')
            key=(split,s['variant'])
            for label in (key,(s['family'],s['variant'])):
                stats[label].update(dict(hits,n=1,actions=len(choices)))
            rows.append(dict(id=s['id'],family=s['family'],pair=s['pair'],variant=s['variant'],
                             split=split,hits=hits,chosen=keys))
    require(digest(model_file)==receipt['model_sha'],'weights changed')
    save(out/'predictions.json',rows)
    save(out/'evaluation.json',dict(model_sha=receipt['model_sha'], paired=len(pair_predictions),
         predictions_sha=digest(out/'predictions.json'),actions_sha=digest(out/'actions.jsonl'),
         totals={'/'.join(k):v for k,v in sorted(stats.items())}))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['export','fit','evaluate'])
    p.add_argument('input',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--model',type=Path)
    args=p.parse_args()
    if args.mode=='evaluate':
        evaluate(args.input,args.model,args.out)
    else:
        {'fit':fit,'export':export}[args.mode](args.input,args.out)
