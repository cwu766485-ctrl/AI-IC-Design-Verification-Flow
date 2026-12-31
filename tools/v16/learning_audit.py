"""Independent audit of one frozen V1.6 export, using only the standard library.

No training, feature generator, scorer, agent, simulator or network imports.
All 24 inputs are reconstructed from the public synthetic records. Labels are
opened separately, after action selection. No private code or data is exported.
"""
import argparse
from array import array
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path
import random
import re

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT/'docs/v1.6'
LOCK = {
    'docs/v1.6/training.sha256': 'b80fcff9490b17bd12c39e8fb6f395e9fb28bcfd733c7bdb783e8b369cd35eb9',
    'docs/v1.6/frozen.sha256': 'dada8fbab0626715dea0716e034fd8a9cd5c692b9dbd1077d08d3781b6b616ff',
    'docs/v1.6/corpus_freeze.sha256': 'd587814071587c14045c5b2cc6a629ef9db5e66bebc2ed979b8962f3034f515d',
    'tools/v16/active.py': '50ce961eeb23c08468b4ee1dc6dc563d9a1227105b5fa538d12eff7af164d825',
    'tools/v16/trace_graph.py': '706a33fc763aafa8ebba3109baac79036d3024a2ee2b624bee3d16b2531c75c5',
}
NAMES = ('fixed', 'random', 'information', 'learned')
SPLITS = ('train', 'validation', 'test')


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    check(not path.is_symlink() and path.is_file(), 'expected regular input')
    return sha256(path.read_bytes()).hexdigest()


def read(path, expected=None):
    if expected:
        check(digest(path) == expected, 'record digest mismatch')
    return json.loads(path.read_bytes())


def groups(parts, samples):
    check(set(parts) == set(SPLITS) and [len(parts[s]) for s in SPLITS] == [18,6,6], 'split sizes')
    owner = {f:g for g, families in parts.items() for f in families}
    check(len(owner) == 30, 'overlapping design families')
    check(len(samples) == len(set(s['id'] for s in samples)) == 2040, 'record count')
    for a,b in zip(samples[::2], samples[1::2], strict=True):
        check(a['family'] == b['family'] and a['pair'] == b['pair'] and
              (a['variant'], b['variant']) == ('named', 'anonymous'), 'broken pair')
    check(len({s['pair'] for s in samples}) == 1020, 'repeat pair')
    check(Counter(s['family'] for s in samples) == {f:68 for f in owner}, 'sample count')
    return owner


def binary_info(ones, bad, n):
    # Exact same summation order as the registered tie-breaks, via set intersections.
    joint = len(ones & bad)
    table = (n-len(ones)-len(bad)+joint, len(bad)-joint, len(ones)-joint, joint)
    terms = []
    for i, freq in enumerate(table):
        if freq:
            row = len(ones) if i >= 2 else n-len(ones)
            col = len(bad) if i % 2 else n-len(bad)
            terms.append(freq/n * math.log2((freq*n)/(row*col)))
    return sum(terms)


def reconstruct(case, obs):
    """All synthetic samples are complete bytes. Deliberately reject missing data."""
    y, e, samples = obs['values'], case['expected'], obs['probes']
    n = len(y)
    check(n == len(samples) == len(e) and n > 0, 'invalid series')
    failed = [i for i in range(n) if y[i] != e[i]]
    if not failed:
        return []
    first = failed[0]
    bad = set(failed)
    w = min(8,len(failed))
    windows = [tuple(range(max(0, first-7), first+1)),
               tuple(failed[math.floor(i*(len(failed)-1)/max(1,w-1))] for i in range(w))]
    incoming = defaultdict(set)
    outgoing = defaultdict(set)
    control = set()
    for item in obs['dependencies']:
        src, dst = item['signal'], item['target']
        incoming[dst].add(src)
        outgoing[src].add(dst)
        if item['priority'][2]:
            control.add(src)
    depth = {x:0 for x in case['outputs']}
    front = set(depth)
    while front:
        step = 1+depth[next(iter(front))]
        front = set().union(*(incoming[k] for k in front)) - depth.keys()
        depth.update(dict.fromkeys(front, step))
    for row in samples:
        check(row.keys() == samples[0].keys() and all(type(v) is int and 0 <= v <= 255
                                                    for v in row.values()), 'not synthetic bytes')
    options = []
    for name in samples[0]:
        if not (incoming[name] or outgoing[name]):
            continue
        values = [row[name] for row in samples]
        different = {i for i in range(n) if values[i] != y[i]}
        changes = {i for i in range(1,n) if values[i] != values[i-1]}
        active = {i for i in range(n) if values[i]}
        m = len(bad)
        features = [1/(depth[name]+1) if name in depth else 0, int(name in case['outputs']),
                    min(len(incoming[name]),16)/16, min(len(outgoing[name]),16)/16,
                    int(name in outgoing[name]), int(name in control), 1.0, len(set(values))/n,
                    len(changes)/n, len(changes & bad)/m, len(changes - bad)/max(n-m,1),
                    len(active)/n, len(active & bad)/m, int(first in changes),
                    (n-len(different))/n, len(different & bad)/m,
                    sum(bool(values[i] & (e[i]^y[i])) for i in bad)/m,
                    max(binary_info(changes,bad,n), binary_info(active,bad,n))]
        for k, ids in enumerate(dict.fromkeys(windows)):
            window = set(ids)
            size = len(ids)
            options.append((name, ids, features + [1-k, size/(max(ids)-min(ids)+1),
                len(window & bad)/size, len(window & changes)/size, 1.0, len({values[i] for i in ids})/size]))
    return options


def score(vector, model):
    x = array('f', vector)
    result = model['base']
    for node in model['trees']:
        while isinstance(node, list):
            feature, threshold, lo, hi = node
            node = hi if x[feature] > threshold else lo
        result += model['rate'] * node
    return result


def split_counts(model):
    counts = Counter()
    stack = list(model['trees'])
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            j, threshold, left, right = node
            check(type(j) is int and 0 <= j < 24 and math.isfinite(threshold), 'tree split')
            counts[model['features'][j]] += 1
            stack.extend([left,right])
        else:
            check(math.isfinite(node), 'tree leaf')
    return counts


def decisions(actions, rng, model):
    rows = [a[2] for a in actions]
    if not rows:
        return [-1]*4, {}
    priorities = dict(fixed=[(-r[1], r[0], r[18]) for r in rows],
                      information=[(r[17],r[20]) for r in rows],
                      learned=[score(r, model) for r in rows])
    ties = {k:[i for i,v in enumerate(vs) if v == max(vs)] for k,vs in priorities.items()}
    ids = [rng.randrange(len(rows)) if k == 'random' else ties[k][0] for k in NAMES]
    return ids, ties


def family_interval(hits, denominator=34):
    """Convolve the exact paired resampling distribution under uniform families."""
    count = len(hits)
    check(2 <= count <= 10 and denominator > 0, 'families')
    dist = Counter({0:1})
    for _ in hits:
        nxt = Counter()
        for subtotal, weight in dist.items():
            for v in hits:
                nxt[subtotal+v] += weight
        dist = nxt
    def quantile(q):
        acc = 0
        for key in sorted(dist):
            acc += dist[key]
            if acc*1000 >= q*(count**count):
                return round(100*key/(denominator*count), 4)
    leave_one = [round(100*(sum(hits)-v)/(denominator*(count-1)), 4) for v in hits]
    return dict(mean=round(100*sum(hits)/(denominator*count), 4),
                ci95=[quantile(25),quantile(975)], draws=sum(dist.values()),
                leave_one_range=[min(leave_one),max(leave_one)])


def summary(families, totals):
    scores = {name:[totals[f+'/named'][name] for f in families] for name in NAMES}
    for name in NAMES[:-1]:
        scores['learned_minus_'+name] = [x-y for x,y in zip(scores['learned'], scores[name])]
    return {k:dict(family_counts=vals, **family_interval(vals)) for k,vals in scores.items()}


def normalized(record):
    """Standardize names by public pin and probe order, retaining all operators."""
    trace = record['trace']
    code = record['rtl']
    m = re.match(r'module core\(input (\w+), (\w+),', code)
    check(m, 'unexpected synthetic interface')
    names = [*m.groups(), *trace['pins'][0], *trace['probes'][0]]
    replace = {s:f'@{i}' for i,s in enumerate(names)}
    check(len(replace) == len(names), 'alias collision')
    clean = re.sub(r'\b[a-zA-Z_]\w*', lambda x:replace.get(x[0],x[0]), code)
    return sha256(clean.encode()).hexdigest()


def shared(index):
    return {a+'_'+b:len(index[a] & index[b]) for a,b in combinations(SPLITS, 2)}


def audit(corpus, train, fitted, scored):
    for path, seal in LOCK.items():
        check(digest(ROOT/path) == seal, 'frozen source mismatch')
        if path.endswith('.sha256'):
            for line in (ROOT/path).read_text().splitlines():
                val, file = line.split()
                check(digest(ROOT/file) == val, 'frozen input mismatch')
    hashes = {f:digest(DOC/f) for f in ['policy.json','training_receipt.json']}
    for f,h in hashes.items():
        check(digest(fitted/f) == h, 'model or receipt drift')
    receipt = read(fitted/'training_receipt.json')
    model = read(fitted/'policy.json', receipt['model_sha'])
    check(len(model['trees']) == 48 and model['features'] == receipt['features']
          and len(model['features']) == 24, 'model schema')
    manifest = read(corpus/'manifest.json', receipt['manifest'])
    parts = read(DOC/'corpus_split.json', manifest['split_sha'])
    rows = manifest['samples']
    owner = groups(parts, rows)
    training = read(train/'training.json')
    train_ids = [s['id'] for s in rows if owner[s['family']]=='train' and s['variant']=='named']
    check(training['samples'] == train_ids and len(train_ids) == 612 and
          training['manifest'] == receipt['manifest'] and
          training['actions_sha'] == receipt['input_sha'] == digest(train/'actions.jsonl'),
          'unexpected training cohort or vectors')
    result = read(scored/'evaluation.json')
    predictions = read(scored/'predictions.json', result['predictions_sha'])
    check(len(predictions) == 816 and result['model_sha'] == hashes['policy.json'] and
          result['actions_sha'] == digest(scored/'actions.jsonl'), 'held-out seal')
    indexes = {k:defaultdict(set) for k in ['rtl', 'stimulus_expected_observed', 'observed',
                                            'whole_choice_set', 'individual_vector']}
    training_log = iter((train/'actions.jsonl').read_text().splitlines())
    eval_log = iter((scored/'actions.jsonl').read_text().splitlines())
    totals, sensitivity, paired = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    window_analysis = defaultdict(Counter)
    positives = train_n = held_n = j = 0
    weights = [0., 0.]
    rng = random.Random(1616)
    for sample in rows:
        family, variant, uid = sample['family'], sample['variant'], sample['id']
        split = owner[family]
        public = read(corpus/'public'/(uid+'.json'), sample['public_sha'])
        obs, case = public['trace'], public['case']
        check(set(public)=={'case','trace','rtl'} and
              set(case)=={'files','top','outputs','observe','expected'} and
              set(obs)=={'pins','values','probes','width','dependencies'}, 'unexpected inputs')
        choices = reconstruct(case,obs)
        if variant == 'named':
            seed = rng.getstate()
        else:
            rng.setstate(seed)
        selected, ties = decisions(choices, random.Random(0) if split=='train' else rng, model)
        # No action or feature can consume this input.
        oracle = read(corpus/'oracle'/(uid+'.json'), sample['oracle_sha'])
        positives_at = set(oracle['changed'])
        labels = [int(name == oracle['target'] and not positives_at.isdisjoint(ids))
                  for name,ids,_ in choices]
        hits = {k:labels[i] if i >= 0 else 0 for k,i in zip(NAMES,selected)}
        hits['reachable'] = int(any(labels))
        canonical = normalized(public)
        pins = tuple(tuple(r.values()) for r in obs['pins'])
        samples = tuple(tuple(r.values()) for r in obs['probes'])
        complete = (pins, tuple(case['expected']), tuple(obs['values']))
        probes = list(obs['probes'][0])
        decisions_by_pos = tuple((probes.index(k),ids,tuple(vec)) for k,ids,vec in choices)
        evidence = (canonical,complete,samples,decisions_by_pos,labels,selected,hits,
                    probes.index(oracle['target']),oracle['changed'])
        if variant == 'named':
            previous = evidence
            indexes['rtl'][split].add(canonical)
            indexes['stimulus_expected_observed'][split].add(complete)
            indexes['observed'][split].add(complete[2])
            vectors = tuple(tuple(v) for _,_,v in choices)
            indexes['whole_choice_set'][split].add(vectors)
            indexes['individual_vector'][split].update(vectors)
        else:
            check(previous == evidence, 'rename changed observations, evidence or decisions')
        if split == 'train':
            if variant == 'named':
                for (_,_,x), y in zip(choices,labels):
                    check(json.loads(next(training_log)) == [x,y,1/len(choices)], 'training row mismatch')
                    weights[y] += 1/len(choices)
                    train_n += 1
                    positives += y
            continue
        for (_,_,x), y in zip(choices,labels):
            check(json.loads(next(eval_log)) == [uid,x,y], 'evaluation row mismatch')
            held_n += 1
        check(predictions[j] == dict(id=uid,family=family,pair=sample['pair'],variant=variant,
              split=split, hits=hits,chosen=selected), 'prediction mismatch')
        j += 1
        for label in (split,family):
            totals[label+'/'+variant].update(hits,n=1,actions=len(choices))
        if variant=='named':
            for method,group in ties.items():
                sensitivity[split+'/'+method].update(top_tied=int(len(group)>1),
                    different_signals=int(len({choices[i][0] for i in group})>1),
                    reversed_hits=labels[group[-1]], strict_hits=int(all(labels[i] for i in group)),
                    best_tie_hits=int(any(labels[i] for i in group)))
            if choices:
                chosen = selected[-1]
                signal = choices[chosen][0]
                same_signal = [k for k, (name, _, _) in enumerate(choices) if name == signal]
                window_analysis[split].update(
                    writer_hit=int(signal == oracle['target']),
                    two_windows=int(len(same_signal) > 1),
                    equal_window_score=int(len(same_signal) > 1 and set(same_signal) <= set(ties['learned'])),
                    first_window_selected=int(chosen == same_signal[0]),
                    first_only_hits=labels[same_signal[0]],
                    last_only_hits=labels[same_signal[-1]])
            for k in NAMES[:-1]:
                delta = hits['learned']-hits[k]
                paired[split+'/'+k][{-1:'loss', 0:'tie', 1:'win'}[delta]] += 1
    check(next(training_log,None) is None and next(eval_log,None) is None
          and train_n == receipt['actions'] and positives == receipt['positive'], 'count drift')
    check(math.isclose(sum(weights),612,abs_tol=1e-8) and
          math.isclose(weights[1]/sum(weights),model['base'],abs_tol=1e-10), 'model prior')
    check(j == len(predictions) == result['paired']*2 and dict(totals) == result['totals'],
          'summary mismatch')
    overlap = {k:shared(v) for k,v in indexes.items()}
    check(not any(overlap[k][pair] for k in ('rtl','stimulus_expected_observed')
                  for pair in overlap[k]), 'cross-split duplication')
    return dict(schema='v16-independent-action-audit-1', manifest_sha=receipt['manifest'],
                model_sha=receipt['model_sha'], training_sha=receipt['input_sha'],
                predictions_sha=result['predictions_sha'], scored_actions_sha=result['actions_sha'],
                training=dict(named_only=len(train_ids), anonymous=0, validation=0,test=0,
                              rows=train_n,positive=positives),
                scored=dict(paired=408, presentations=j, actions=held_n),
                feature_split_counts=split_counts(model), selected_window=window_analysis,
                cross_split_common_unique=overlap, identical_rename_pairs=len(rows)//2,
                totals={k:v for k,v in totals.items() if k.endswith('/named')},
                paired_learned_vs=paired, order_sensitivity=sensitivity,
                intervals_pp={s:summary(parts[s],totals) for s in SPLITS[1:]})


def public_summary():
    """Only verify the published score tables, pairing, and family resampling."""
    report = read(DOC/'learning_audit.json')
    parts = read(DOC/'corpus_split.json')
    frozen = read(DOC/'training_receipt.json')
    check(report['model_sha'] == frozen['model_sha'] == digest(DOC/'policy.json'), 'policy mismatch')
    rows = read(DOC/'predictions.json',report['predictions_sha'])
    check(len(rows) == 816 and len({s['pair'] for s in rows}) == 408, 'missing held-out cases')
    totals = defaultdict(Counter)
    for a,b in zip(rows[::2],rows[1::2],strict=True):
        check((a['variant'],b['variant']) == ('named','anonymous') and
              all(a[k]==b[k] for k in ('pair','family','split','chosen','hits')), 'pair mismatch')
        check(a['split'] in SPLITS[1:] and a['family'] in parts[a['split']], 'wrong partition')
        for k in (a['family'], a['split']):
            totals[k+'/named'].update(a['hits'], n=1)
    check(set(totals) == set(report['totals']) and all(
        counter == {k:v for k,v in report['totals'][name].items() if k!='actions'}
        for name,counter in totals.items()), 'public score mismatch')
    result = {s:summary(parts[s],totals) for s in SPLITS[1:]}
    check(result == report['intervals_pp'], 'public confidence interval drift')
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--public',action='store_true')
    keys = ('corpus','train','fitted','scored')
    for key in keys:
        cli.add_argument('--'+key,type=Path)
    args = cli.parse_args()
    paths = {k:getattr(args,k) for k in keys}
    if args.public and not any(paths.values()):
        data = public_summary()
    elif not args.public and all(paths.values()):
        data = audit(**paths)
    else:
        cli.error('choose --public or supply all four local directories')
    print(json.dumps(data,sort_keys=True,indent=2))
