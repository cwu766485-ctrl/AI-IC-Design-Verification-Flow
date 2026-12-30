import shutil

import pytest

from tools.v14r3 import evaluate, pair, validation
from tools.v14r3.agent import ROOT, read, save


def test_rank_uses_end_of_tie_and_correct_file():
    groups = [dict(tail=1, spans=[['bench.sv',2,3]]),
              dict(tail=6, spans=[['unit.sv',2,4]])]
    assert evaluate.rank(groups, 3) == 6
    assert not evaluate.hit(6)
    assert evaluate.rank(groups, 5) == 0
    assert not evaluate.hit(0)


def test_equal_ranks_with_different_decisions_fail():
    def make(reason):
        return dict(ranks={},report=dict(status='ABSTAIN',reason=reason))
    assert not evaluate.agreement(make('TRUNCATED'), make('NO_PUBLIC_MATCH'))


def test_fail_closed_without_seal(tmp_path, monkeypatch):
    save(tmp_path/'predictions.json', dict(count=1))
    monkeypatch.setattr(validation, 'validate', lambda t: dict(count=2))
    with pytest.raises(ValueError):
        validation.check_seal(tmp_path)


def test_gate_does_not_pool_away_losses_or_abstentions():
    sides = ('plain','renamed')
    def scores(s,r):
        return dict(n=10,pool=10,arms={k:dict(top5=(s if k=='S' else r), mrr=.7)
                                       for k in evaluate.ARMS})
    families = {'a':{k:scores(10,9) for k in sides}, 'b':{k:scores(1,9) for k in sides}}
    totals = {s:dict(joint=20,n=20,precision=1,coverage=.5,issued=10,confirmed=10) for s in sides}
    assert evaluate.gate(totals, families)['verdict'] == 'FAIL'
    for side in sides:
        families['a'][side] = scores(9,9)
    assert evaluate.gate(totals,families)['verdict'] == 'PASS'
    totals['renamed'].update(precision=None,coverage=0,issued=0,confirmed=0)
    assert evaluate.gate(totals,families)['verdict'] == 'FAIL'


@pytest.fixture
def packet(tmp_path, monkeypatch):
    folder = shutil.copytree(ROOT/'examples/v14r3/packet',tmp_path/'input')
    expected = read(folder/'case.json')['expected']
    before = expected.copy()
    before[5] ^= 1
    calls = []
    def fake(path, name, size):
        calls.append(name)
        return (before if name == 'unit.sv' else expected), 1
    monkeypatch.setattr(pair,'measure',fake)
    session = tmp_path/'session'
    anchor = pair.begin(folder,session)['seal']
    shutil.copyfile(ROOT/'examples/v14r3/patches/correct.sv',folder/'candidate.sv')
    return folder,session,anchor,calls


def test_review_consumes_only_one_new_attempt(packet):
    folder,session,anchor,calls = packet
    assert pair.finish(folder,session,anchor)['status'] == 'PUBLIC_PASS'
    with pytest.raises(FileExistsError):
        pair.finish(folder,session,anchor)
    assert calls == ['unit.sv','candidate.sv']


@pytest.mark.parametrize('key',['unit.sv','bench.sv','case.json','baseline.json'])
def test_pair_rejects_changed_artifact_before_simulation(packet, key):
    folder,session,anchor,calls = packet
    path = (session if key=='baseline.json' else folder)/key
    path.write_bytes(path.read_bytes()+b' ')
    with pytest.raises(ValueError):
        pair.finish(folder,session,anchor)
    assert calls == ['unit.sv']


def test_pair_failure_spends_last_attempt(packet, monkeypatch):
    folder,session,anchor,_ = packet
    monkeypatch.setattr(pair,'measure',lambda *args:([0]*8, 2))
    with pytest.raises(ValueError):
        pair.finish(folder,session,anchor)
    with pytest.raises(FileExistsError):
        pair.finish(folder,session,anchor)


def test_original_recovery_never_cancels_new_failure():
    result = pair.compare([0,1,1],[1,0,1],[0,1,0])
    assert result['recovered'] == 2 and result['regressed'] == 1
    assert result['status'] == 'REGRESSION' and result['first_regression']['checkpoint'] == 2
    assert pair.compare([0,1],[1,0],[1,1])['status'] == 'INCOMPLETE'
    with pytest.raises(ValueError):
        pair.compare([0],[0],[1])


def test_independent_recovery_score_can_cancel_when_change_score_is_positive():
    from tools.v14r3.audit import dynamic
    order = {'other':1, 'here':2}
    changed = [('here',4,4,4)]
    assert dynamic(order,changed,4,4,'R') == order
    assert dynamic(order,changed,4,4,'X') == {'here':1,'other':2}


def test_rank_auditor_rejects_invalid_groups():
    from tools.v14r3.audit import tails
    with pytest.raises(ValueError):
        tails([dict(tail=2,spans=[['unit.sv',2,3]])])
