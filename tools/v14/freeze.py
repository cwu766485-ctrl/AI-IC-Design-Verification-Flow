"""Seal methods before generating the confirmation split. No performance-driven resampling."""
from pathlib import Path
import sys
from importlib.metadata import version

from runtime.phase16 import read, digest
from runtime.phase16f import canonical_sha
from tools.v12.offline import write
from tools.v13.isolate import ROOT, _require
from tools.v14.corpus_verify import schedule, source_groups, verify
from tools.v14.fit import verify_fit, KIT
from tools.v14.isolate import POLICY, code, bridge, validate


def frozen(o):
    configs = [POLICY, POLICY.with_name('corpus.json'), ROOT/'configs/v1.4/perturb.json']
    coordinator = [ROOT/'tools/v14'/(s+'.py') for s in
                   ('isolate','fit','corpus','corpus_templates','corpus_verify','freeze')]
    weights = o/'train/trained/fit/model.json'
    validation = o/'admission/validation'
    _require(validate(validation,o/'splits/validation',weights)==read(validation/'receipt.json'),
             'validation receipt changed')
    split_ids = {s: set(schedule(s)) for s in ('train','validation','confirm')}
    _require(sum(map(len,split_ids.values()))==len(set.union(*split_ids.values())), 'overlapping packets')
    return dict(programs=canonical_sha(code()), bridge=canonical_sha(bridge()), kit=KIT,
                dependencies=dict(python=sys.version.split()[0],pyslang=version('pyslang'),pyvcd=version('pyvcd')),
                coordinator={p.name:digest(p) for p in configs+coordinator},
                split_ids={s:canonical_sha(sorted(v)) for s,v in split_ids.items()},
                training=verify_fit(o/'train',o/'splits/train')['model_sha256'],
                source_audit=source_groups(), validation=verify(o/'splits/validation','validation'),
                validation_predictions=read(validation/'receipt.json')['predictions'])


def lock(o):
    _require(not (o/'splits/confirm').exists(), 'confirmation must not exist before lock')
    write(o/'method.json', frozen(o))


def confirm(o):
    _require(read(o/'method.json')==frozen(o), 'method changed before confirmation')
    from tools.v14.corpus import generate
    from tools.v14.isolate import predict
    src = o/'splits/confirm'
    generate(src,'confirm')
    predict(o/'admission/confirm',src,o/'train/trained/fit/model.json')
    _require(read(o/'method.json')==frozen(o), 'method changed after confirmation')
