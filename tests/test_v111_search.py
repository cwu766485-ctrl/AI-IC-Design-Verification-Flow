from hashlib import sha256

import pytest

from tests.test_v111_joint import fixture
from tests.test_v111_transition_proof import _prove
from tools.v14r2.spectrum import encoded
from tools.v17.repair import choose
from tools.v110.replica.observer import record
from tools.v110.replica import search as baseline
from tools.v111 import search


def test_full_tie_and_fallback(tmp_path):
    rtl = """module unit(input clk,e,output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
  ;
  ;
end
endmodule"""
    _, folder, rows = _prove(tmp_path, rtl, {4: "if (e) y <= 1'b0;"}, {5: "if (e) y <= 1'b0;"})
    results = {sha256(encoded(r['edits'])).hexdigest():r for r in rows}
    strict = dict(attempts=list(results), **choose(list(results), results))
    final = search.admit(folder, strict, results)
    assert strict['selected'] is None and final['selected'] == next(iter(results))
    assert final['proof']['reason'] == 'COMPARED_NEXT_STATE'
    assert final['proof']['members'] == list(results)
    rows[1]['tree'] = '0'*64
    assert search.admit(folder, strict, results)['selected'] is None
    with pytest.raises(ValueError):
        search.admit(folder, dict(strict, status='UNIQUE'), results)


@pytest.mark.parametrize('verdict', ['UNKNOWN','DISTINCT'])
def test_abstain_on_partial_proof(monkeypatch, verdict):
    cache = {k:dict(status='PASS',edits=[{}]) for k in 'abc'}
    def proof(folder, candidates):
        assert len(candidates) == 3
        return dict(candidates=3, status=verdict, reason='test')
    monkeypatch.setattr(search, 'certify', proof)
    monkeypatch.setattr(search, 'certify_transition', proof)
    side = dict(attempts=list(cache), **choose(list(cache), cache))
    assert search.admit(None, side, cache)['selected'] is None


def test_baseline_stays_intact_and_budget_is_shared(tmp_path):
    folder, _ = fixture(tmp_path/'public', 'capture')
    trace = record(folder)
    ref = baseline.run(folder, trace, cap=24)
    report = search.run(folder, trace, cap=24, compare=True)
    sides = report['decisions']
    assert sides['A24'] == ref['decisions']['rebuild24']
    assert report['joint'] and sides['D24']['selected']
    assert sides['D24']['kinds'][sides['D24']['selected']] == 'joint-accept-capture'
    for raw, other in [('A24','B24'),('C24','D24')]:
        assert sides[raw]['attempts'] == sides[other]['attempts']
        assert len(sides[raw]['attempts']) <= 24
    assert report['simulations'] == 1 + sum(r['simulations'] for r in report['results'].values())


def test_local_difference_outside_branch_can_be_proved_unobservable(tmp_path):
    rtl = """module unit(input clk,e, output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
end
endmodule"""
    _, folder, rows = _prove(tmp_path, rtl, {3: 'if (e) y <= e ^ e;'}, {3: 'if (e) y <= !e;'})
    results = dict(zip('ab', rows))
    final = search.admit(folder, dict(attempts=list(results), **choose(list(results), results)), results)
    assert final['status'] == 'EQUIVALENT'
    assert final['proof']['proofs'][0]['ordered_writes_equal']


def test_no_admission_after_transient_nba_pulse(tmp_path):
    rtl = """module unit(input clk,e, output reg y);
always @(posedge clk) begin
  if (e) y <= 1'b1;
  ;
end
endmodule"""
    _, folder, rows = _prove(tmp_path, rtl, {3: "if (e) y <= 1'b0;"}, {4: "if (e) y <= 1'b0;"})
    results = dict(zip('ab', rows))
    final = search.admit(folder, dict(attempts=list(results), **choose(list(results), results)), results)
    assert final['status'] == 'AMBIGUOUS' and final['selected'] is None
    assert final['proof']['transition_reason'] == 'NBA_SCHEDULE_MISMATCH'
