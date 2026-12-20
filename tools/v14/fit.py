"""Train once, without exposing repaired sources, validation or confirmation to the trainer."""
import json
from pathlib import Path
import sys
import subprocess
from time import perf_counter

from runtime.phase16 import digest, read
from tools.v12.offline import write
from tools.v13.isolate import _require, ROOT
from tools.v14.corpus_verify import verify, source_groups
from tools.v14.isolate import sandbox, validate, predict, ENV, POLICY

KIT = {'rank_train.py':'dde4b4a514afa86cdd24b55d2c7323201f06eb10987cb8c8ee37b855da362112',
       'rank_infer.py':'6d3e90c2ee79132a88b9f82b8cd053b9ab30cf544898ae2484ee2525169eff84'}


def hit(k, target):
    return k[0] == 'unit.sv' and k[1] <= target <= k[2]


def records(src, features):
    info = verify(src, 'train')
    seal = validate(features, src, extract=True)
    _require(seal == read(features/'receipt.json'), 'features seal')
    rows, pairs = [], 0
    for n, label in read(src/'truth.json').items():
        if label['variant'] != 'plain':
            continue
        pred = read(features/'forward'/(n+'.json'))
        items = [dict(x=r['meta']['x'], y=int(hit(r['span'], label['target'])))
                 for r in pred['universe'] if r['meta']]
        pos = sum(i['y'] for i in items)
        pairs += pos*(len(items)-pos)
        rows.append(dict(group=label['family'], case=label['pair'], split='train', items=items))
    _require(pairs*1024 <= read(POLICY)['fit']['memory_limit_bytes'], 'pair memory limit')
    _require(len(rows) == info['pairs'], 'canonical rendering count')
    raw = ''.join(json.dumps(r, sort_keys=True, allow_nan=False)+'\n' for r in rows)
    return raw, pairs, info, seal


def train(out, src, kit):
    source_groups()
    for name, sha in KIT.items():
        _require(digest(kit/name)==sha, 'kit identity')
    _require(digest(ROOT/'tools/v14/rank_infer.py')==KIT['rank_infer.py'], 'inference drift')
    features = out/'features'
    if not features.exists():
        predict(features, src, extract=True)
    raw, pairs, provenance, seal = records(src, features)
    input_file = out/'train.jsonl'
    with input_file.open('x') as file:
        file.write(raw)
    cmd = sandbox({'/kit/'+p:kit/p for p in KIT} | {'/train.jsonl':input_file})
    dest = out/'trained'
    dest.mkdir(mode=0o700)
    start = perf_counter()
    subprocess.run(cmd+['--bind', str(dest.resolve()), '/result', '--', sys.executable, '-B',
                        '/kit/rank_train.py','/train.jsonl','/result/fit'], check=True, env=ENV)
    duration = perf_counter()-start
    model = dest/'fit/model.json'
    receipt = dest/'fit/training_receipt.json'
    r = read(receipt)
    _require(r['pairs']==pairs and r['input_sha256']==digest(input_file), 'fit drift')
    write(out/'receipt.json',dict(**r, seconds=duration, kit=KIT, pair_memory_estimate=pairs*1024,
          provenance=provenance, feature_predictions=seal['predictions'], policy=digest(POLICY),
          model_sha256=digest(model), receipt_sha256=digest(receipt), fit=read(model),
          canonical='plain', network='unshared', trainer_inputs=['train.jsonl',*KIT]))


def verify_fit(out, src):
    receipt = read(out/'receipt.json')
    raw, pairs, info, seal = records(src, out/'features')
    _require((out/'train.jsonl').read_text()==raw and
             receipt['input_sha256']==digest(out/'train.jsonl') and
             receipt['model_sha256']==digest(out/'trained/fit/model.json') and
             receipt['fit']==read(out/'trained/fit/model.json') and receipt['provenance']==info and
             receipt['receipt_sha256']==digest(out/'trained/fit/training_receipt.json') and
             receipt['feature_predictions']==seal['predictions'] and receipt['pairs']==pairs
             and receipt['policy']==digest(POLICY) and receipt['kit']==KIT, 'training provenance')
    return receipt
