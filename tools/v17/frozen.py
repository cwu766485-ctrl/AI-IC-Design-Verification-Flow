"""Check provenance of the archived offline comparison before opening any verdicts."""
from hashlib import sha256
from pathlib import Path
import argparse
from tempfile import TemporaryDirectory

from tools.v14r2.isolation import digest, read
from tools.v14r2.spectrum import encoded, require
from tools.v17.evaluate import FROZEN, WORKER, code_tree

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT/'docs/v1.7'


def fixtures(synthetic, upstream, plan):
    cohort = read(DOC/'cohorts.json')
    require(digest(DOC/'cohorts.json')==plan['cohort'] and
            digest(synthetic/'lock.json')==read(DOC/'selection.json')['holdout_lock'] and
            digest(synthetic/'manifest.json')==cohort['synthetic_manifest'], 'cohort drift')
    lock = read(synthetic/'lock.json')
    require(lock['generator']==digest(ROOT/'tools/v17/holdout.py'), 'generator drift')
    rows = read(synthetic/'manifest.json')
    require([{k:v for k,v in r.items() if k!='checked'} for r in rows]==lock['rows'] and
            sorted(r['id'] for r in rows)==read(synthetic/'ids.json'), 'unmatched manifest')
    for row in rows:
        require(all(digest(synthetic/row['id']/f)==h for f,h in row['hashes'].items()), 'fixture drift')
    require(read(upstream/'export/projects.json')==cohort['projects'] and
            read(upstream/'ids.json')==sorted(cohort['projects']), 'projects drift')
    for i, files in plan['inputs'].items():
        require(all(digest(upstream/i/name)==h for name,h in files.items()), 'upstream drift')
    extra = {i+'/'+f:digest(upstream/i/'stress'/f) for i in plan['inputs']
             for f in ('bench.sv','case.json')}
    require(sha256(encoded(extra)).hexdigest()==plan['stress']==cohort['stress'], 'stress drift')


def check_all(synthetic, staged, decisions, pins):
    live = staged/'live'
    trial = live/'trial'
    require(digest(trial/'seal.json')==pins['trial'] and
            digest(trial/'plan.json')==read(trial/'seal.json')['plan.json'], 'unregistered trial')
    fixtures(synthetic,live,read(trial/'plan.json'))
    with TemporaryDirectory() as tmp:
        source = code_tree(Path(tmp)/'tree')
    for group, root in [('syn',synthetic),('live',live),('dev',staged/'dev')]:
        folder = decisions/(group+'choices')
        require(digest(folder/'seal.json')==pins[group], 'decision seal drift')
        seal = read(folder/'seal.json')
        require(seal['source']==FROZEN and seal['code']==source and
                seal['worker']==sha256(WORKER.encode()).hexdigest(), 'worker drift')
        require(set(seal['decisions'])==set(read(root/'ids.json')), 'missing decision')
        for uid, h in seal['decisions'].items():
            require(digest(folder/(uid+'.json'))==h, 'decision drift')
    print('verified frozen inputs and decisions')


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for field in ('synthetic','staged','decisions','pins'):
        p.add_argument(field,type=Path)
    args = p.parse_args()
    check_all(args.synthetic,args.staged,args.decisions,read(args.pins))
