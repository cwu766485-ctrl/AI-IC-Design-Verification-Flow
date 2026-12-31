"""The public feedback is recountable without downloading any third-party RTL."""
import csv
import io
import json
import shutil

import pytest

from tools.v110.replica.recount import ledger,read,ROOT,robustness,study


def test_injected_and_natural_evidence_never_pool():
    pins=read(ROOT/'pins.json')
    writer=csv.writer(io.StringIO())
    natural=study('natural',['c','d'],'independence',148,ROOT,pins,writer)
    injected=study('injected',['inject'],'injection-audit',154,ROOT,pins,writer)
    assert natural['n']==6 and natural['errors']==2
    assert injected['n']==3 and injected['errors']==0
    assert not natural['comparison']['192']['distributed_gain']
    assert not injected['comparison']['192']['distributed_gain']
    assert injected['comparison']['24']['losses']==1
    assert len(robustness(ROOT))==5


@pytest.mark.parametrize('mutation',['missing','inflate','label','seal'])
def test_redacted_scores_fail_closed(tmp_path,mutation):
    pins=read(ROOT/'pins.json')
    for suffix in ('.json','-seal.json','-preflight.json'):
        shutil.copyfile(ROOT/('c'+suffix),tmp_path/('c'+suffix))
    path=tmp_path/'c.json'
    data=read(path)
    item=next(r for r in data['rows'].values() if 'arms' in r)
    if mutation=='missing':
        data['rows'].pop(next(iter(data['rows'])))
    if mutation=='inflate':
        item['arms']['rebuild192']['passed']=True
    if mutation=='label':
        item['profile']='use-private'
    if mutation=='seal':
        (tmp_path/'c-seal.json').write_bytes(b'{}')
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        ledger('c',pins,tmp_path)


def test_local_transfer_aggregate_not_influenced_by_development():
    from tools.v17.stats import compare,mapping
    projects={'A':'owner1/p','B':'owner2/q','C':'owner3/r'}
    _,pairs=mapping(projects)
    base=dict.fromkeys(projects,False)
    for winners,min_delta in [('A',0),('AB',50)]:
        alt={key:key in winners for key in base}
        assert compare(pairs,alt,base)['min_leave_one_family_out_pp']==min_delta


def test_complete_recount():
    from tools.v110.recount import DOC, recount
    from tools.v110.replica.recount import recount as replicate

    for folder, compute in ((DOC/'offline', recount), (ROOT, replicate)):
        result, cases = compute()
        assert read(folder/'summary.json') == result
        assert (folder/'cases.csv').read_text() == cases


def test_output_register_controls_are_bound_to_the_selected_projects():
    from hashlib import sha256
    from tools.v110 import phase_challenge

    freeze = read(ROOT/'phase-freeze.json')
    controls = read(ROOT/'phase-checks.json')
    receipt = read(ROOT/'phase-preflight.json')
    assert sha256(ROOT.parents[2].joinpath('tools/v110/phase_challenge.py').read_bytes()).hexdigest() == freeze['recipe']
    assert freeze['files'] == receipt['files']
    assert len(controls) == 4 and controls.keys() == receipt['projects'].keys()
    for uid, raw in controls.items():
        assert receipt['projects'][uid]['mutation'] == phase_challenge.CLASS
        assert raw['v16'] == 'PASS'
        for name in phase_challenge.SPLITS:
            old = raw['splits'][name+'_mutant']
            good = raw['splits'][name+'_upstream']
            preflight = receipt['checks'][uid]['checks'][name]
            assert good['discriminates'] and old['discriminates']
            assert old['points'] == good['points'] == preflight['points']
            assert old['errors'] == preflight['original_errors'] > 0
            assert good['errors'] == preflight['fixed_errors'] == 0


def test_new_tree_counts_require_valid_observation_and_extra_pass():
    from tools.v110.replica.diagnose import contrast

    def ok(tree):
        return dict(tree=tree, status='PASS', errors=0)

    old = dict(trials=[ok('same')])
    new = dict(trials=[ok('same'), ok('extra'), ok('extra'),
                       dict(status='REJECTED', tree=None)], tree='extra', passed=False,
               status='UNIQUE')
    report = contrast(old, new)
    assert report['only_new'] == report['only_new_public_pass'] == 1
    assert report['outcome'] == 'FAILED_EXTRA' and not report['verified_new_tree']
    assert contrast(old, dict(new, passed=True))['verified_new_tree']
    assert not contrast(old, dict(new, tree='same', passed=True))['verified_new_tree']
    assert contrast({}, dict(error='PREFLIGHT_BLOCKED'))['outcome'] == 'PREFLIGHT_BLOCKED'
    with pytest.raises(ValueError, match='inconsistent'):
        contrast(dict(trials=[dict(tree='same', status='FAIL', errors=4)]), new)


def test_diagnostic_recount():
    from tools.v110.replica.diagnose import diagnose

    counts, rows = diagnose()
    assert counts == read(ROOT/'diagnostics.json')
    assert rows == (ROOT/'diagnostics.csv').read_text()
