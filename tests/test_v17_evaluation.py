"""No real model or history access. Exercise the failure boundaries of the evaluator."""
from hashlib import sha256

import pytest

from tests.test_v17_repair import design
from tools.v14r2.isolation import save, digest
from tools.v14r5.packet import packet
from tools.v17 import attribution, evaluate, leafcheck, frozen


def test_counterexample():
    source = 'module unit(input [2:0] x, output z); assign z = x > 3; endmodule'
    same = leafcheck.compare_leaf(source,source.replace('> 3','>= 4'))
    assert same['vectors']==8 and same['status']=='ALL_BINARY_INPUTS'
    bad = leafcheck.compare_leaf(source,source.replace('> 3','>= 3'))
    assert bad['differences']==1 and bad['status']=='COUNTEREXAMPLE'


@pytest.mark.parametrize('text', [
    'module m(input clk,output reg q); always @(posedge clk) q<=~q; endmodule',
    'module m(input [13:0] x,output z); assign z=x[0]; endmodule',
    'module m(input x,output z); assign #1 z=x; endmodule',
    'module a; endmodule module b; endmodule',
])
def test_no_truth_table_claim_for_unsupported_leaf(text):
    assert leafcheck.compare_leaf(text,text)['status']=='UNSUPPORTED'


def test_attribution_stages_are_separate_from_measurement():
    target = {1,2}
    negatives = dict(passed=False,status='UNKNOWN')
    assert attribution.diagnose(target,{1},[],negatives)['first']=='outside_exact_vocabulary'
    assert attribution.diagnose(target,target,[{1}],negatives)['first']=='single_cutoff'
    assert attribution.diagnose(target,target,[{1},{2}],negatives)['first']=='pair_cutoff'
    assert attribution.diagnose(target,set(),[],dict(passed=True))['first']=='verified'
    with pytest.raises(ValueError):
        attribution.diagnose(target,target,[target],negatives)


def test_selection_does_not_trust_mutated_receipt(tmp_path):
    root = tmp_path/'x'
    root.mkdir()
    src = design(root/'public')
    entry = dict(inputs=packet(src),results={},decisions={'joint':{'24':dict(
        attempts=[],status='UNIQUE',selected='not-a-real-patch',passing=1)}})
    with pytest.raises(ValueError,match='verdict'):
        evaluate.verify_one(root,entry,['private'])
    (src/'main.v').write_text('changed')
    with pytest.raises(ValueError,match='input drift'):
        evaluate.verify_one(root,entry,['private'])


def test_worker_failure_kept_and_seal_rechecked(tmp_path):
    code = tmp_path/'selection'
    code.mkdir()
    save(tmp_path/'ids.json',['z'])
    (tmp_path/'z').mkdir()
    src = design(tmp_path/'z/public')
    path = code/'z.json'
    save(path,dict(inputs=packet(src),error='TimeoutExpired'))
    save(code/'seal.json',dict(source=evaluate.FROZEN, decisions={'z':digest(path)},
        worker=sha256(evaluate.WORKER.encode()).hexdigest()))
    pin = digest(code/'seal.json')
    out = evaluate.verify(tmp_path,code,pin,1,['private','stress'])
    assert out['rows']=={'z':dict(error='TimeoutExpired')}
    path.write_text('{}')
    with pytest.raises(ValueError,match='selection drift'):
        evaluate.verify(tmp_path,code,pin,1,['private','stress'])


def test_changed_sealed_fixture_rejected(tmp_path, monkeypatch):
    doc, src = tmp_path/'doc', tmp_path/'synthetic'
    doc.mkdir()
    (src/'x').mkdir(parents=True)
    original = src/'x/bench.sv'
    original.write_text('old')
    row = dict(id='x',hashes={'bench.sv':digest(original)})
    save(src/'lock.json',dict(generator=digest(frozen.ROOT/'tools/v17/holdout.py'),rows=[row]))
    save(src/'manifest.json',[dict(**row,checked={})])
    save(src/'ids.json',['x'])
    save(doc/'selection.json',dict(holdout_lock=digest(src/'lock.json')))
    save(doc/'cohorts.json',dict(synthetic_manifest=digest(src/'manifest.json')))
    monkeypatch.setattr(frozen,'DOC',doc)
    original.write_text('changed')
    with pytest.raises(ValueError,match='fixture drift'):
        frozen.fixtures(src,tmp_path,dict(cohort=digest(doc/'cohorts.json')))


def test_published_denominators_and_closed_receipts():
    from tools.v17 import recount
    recount.main()


def test_downgrade_to_development_cannot_change_official_verification(tmp_path):
    import shutil
    from tools.v17 import recount
    root = tmp_path/'offline'
    shutil.copytree(recount.DOC/'offline',root)
    data = evaluate.read(root/'syn.json')
    data['fixtures'] = ['private']
    (root/'syn.json').write_text(evaluate.encoded(data).decode())
    with pytest.raises(ValueError,match='cohort drift'):
        recount.offline(root)
