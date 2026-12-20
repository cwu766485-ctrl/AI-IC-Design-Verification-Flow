"""Independent receipts and sanitized export. Raw traces never enter the output directory."""
import json
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree

from runtime.phase16 import digest, read
from tools.v12.transfer.score import require
from tools.v13.isolate import ROOT
from tools.v14 import corpus_verify, diagnostic_verify, perturb_verify, preflight
from tools.v14.evaluate import export
from tools.v14.freeze import frozen
from tools.v14.isolate import POLICY


def save(path, obj):
    with path.open('x') as f:
        json.dump(obj, f, indent=2, sort_keys=True, allow_nan=False)
        f.write('\n')


def suite(path):
    tests = ElementTree.parse(path).findall('testsuite')
    counts = {k:sum(int(s.get(k)) for s in tests) for k in ('tests','errors','failures','skipped')}
    require(len(tests)>0 and counts['tests']>0 and not any(counts[k] for k in ('errors','failures','skipped')),
            'incomplete suite')
    cases = [c.get('classname','')+'.'+c.get('name','') for s in tests for c in s.findall('testcase')]
    require(len(set(cases))==counts['tests'],'test scope')
    return dict(**counts, sha256=digest(path)), set(cases)


def verify(out, old, kit):
    o = out.parent
    require(read(o/'method.json')==frozen(o), 'frozen model or protocol changed')
    pre = o/'preflight'
    replay = read(o/'replay/receipt.json')
    require(preflight._verify_manifest(kit,preflight.KIT_MANIFEST)==10 and
            digest(pre/'audit.json')==digest(kit/'audit_result.json') and
            digest(pre/'demo.json')==digest(kit/'demo_result.json') and
            read(pre/'demo_sv.json')==dict(read(pre/'demo.json'),sv='27 runs matched Python') and
            'Ran 4 tests' in (pre/'kit.log').read_text() and (pre/'kit.log').read_text().strip().endswith('OK'),
            'invalid kit receipts')
    require(digest(o/'replay/historical.json')==replay['historical_sha256']==
            digest(ROOT/'docs/v1.3/closure/results.json') and replay['pin']==preflight.PIN
            and replay['dependencies']==preflight.snapshot(), 'historical or dependency drift')
    subprocess.run(['git','diff','--exit-code',preflight.PIN,'--','runtime','tools/v13','tools/v12',
                    'configs/v1.3','docs/v1.3','aicflow'],cwd=ROOT,check=True)
    base, bnames = suite(pre/'base.xml')
    full, fnames = suite(o/'v14.xml')
    require(base['tests']==725 and bnames<fnames and
            all('test_v14' in s for s in fnames-bnames), 'baseline or new tests missing')
    tests = dict(baseline=base, total=full, new=len(fnames-bnames), kit=4, kit_demo_sv=27,
                 dependencies=replay['dependencies'], kit_manifest=preflight.KIT_MANIFEST)
    source = {part:corpus_verify.verify(o/'splits'/part,part) for part in ('train','validation','confirm')}
    source['similarity'] = corpus_verify.source_groups()
    perturb = perturb_verify.verify(o/'perturb',o/'mechanism-final')
    diag = diagnostic_verify.verify(o/'diagnose')
    require(diag==read(o/'diagnose/public/diagnostic_audit.json'),'diagnostic audit drift')
    out.mkdir(parents=True,mode=0o700)
    results = export(o,old,out)
    require(results['packets']==694 and results['attempts']==694*14, 'matrix denominator')
    save(out/'gates.json',dict(**results, method_sha256=digest(o/'method.json'), engineering='PASS',
         budget_errors=0, citation_errors=0, split_overlap=0, default_changed=False,
         historical_gate=replay['synthetic_gate'], external=read(POLICY)['external'],
         active_diagnosis='DICTIONARY_ONLY', verified_repairs=0,
         real_agent='NOT_RUN', real_model_runs=0, private_dut_runs=0, sealed_nine_runs=0,
         release=False, generalization='INCOMPLETE', overall='RESEARCH_ONLY'))
    save(out/'tests.json',tests)
    save(out/'source_audit.json',source)
    save(out/'perturbation.json',perturb)
    for src,name in [(o/'diagnose/simulation.json','simulation.json'),
                     (o/'diagnose/public/diagnostic.csv','diagnostic.csv'),
                     (o/'diagnose/public/diagnostic_audit.json','diagnostic_audit.json'),
                     (o/'mechanism-final/results.json','mechanism.json'),
                     (o/'train/receipt.json','training_receipt.json'),
                     (o/'train/trained/fit/model.json','model.json'),
                     (o/'train/trained/fit/training_receipt.json','trainer_raw.json'),
                     (o/'replay/receipt.json','historical_replay.json'),
                     (o/'method.json','method.json'),(POLICY,'protocol.json'),
                     (POLICY.with_name('corpus.json'),'corpus.json'),
                     (POLICY.with_name('perturb.json'),'perturb.json'),
                     (POLICY.parent/'contracts/diagnose.json','contract.json')]:
        shutil.copyfile(src,out/name)
    return results
