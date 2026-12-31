from copy import deepcopy
import pytest

from tools.v16 import score as s


def population():
    return [dict(case=i,arm=a,order=order,
                 repository=s.POLICY['independent_faults'][int(i)-1].split('@')[0],
                 passed=True,by_fixture=True,eligible=True,bound=True,isolated=True,
                 edits=1,bad_quotes=0,simulations=2,input=100,cached=50,uncached=50,
                 output=10,total=110,seconds=2,tools=2,widths=dict(public=1,extra=1),
                 public=dict(checked=1,failures=0,passed=True),extra=dict(checked=3,failures=0,passed=True))
            for i,order in s.ORDER.items() for a in order]


def test_empirical_distribution_and_missing_denominators():
    rows=population()
    a,b=rows[:2]
    assert s.estimate([dict(A=a,B=b)],'A','B')['total_pct']==0
    b.update(total=55)
    pairs=[dict(A=a,B=a),dict(A=a,B=b)]
    assert s.interval(pairs,'A','B')['total_pct']==dict(lower=0,upper=50,undefined=0)
    a['tools']=0
    assert s.interval(pairs,'A','B')['tools_pct']==dict(lower=None,upper=None,undefined=4)


def test_reject_missing_or_reordered():
    rows=population()
    for invalid in (rows[:-1],rows[::-1],rows[:5]+rows):
        with pytest.raises(ValueError,match='incomplete'):
            s.summarize(invalid,0)


@pytest.mark.parametrize('change',[dict(total=111),dict(simulations=1),dict(seconds=601),
    dict(bound=False),dict(by_fixture=False),dict(passed=False),dict(bad_quotes=-1),
    dict(repository='unregistered'),dict(extra=dict(checked=0,failures=0,passed=True))])
def test_reject_forged_receipts(change):
    rows=population()
    rows[0].update(change)
    with pytest.raises(ValueError):
        s.summarize(rows,0)


def test_different_public_and_hidden_widths_never_overwrite_original():
    rec=dict(eligible=True,bound=True,width=8,tests_pass=False,public=dict(width=8,failures=0),
             extra=dict(width=16,failures=0))
    pre=dict(checks=dict(public_fixed=dict(width=8),private_fixed=dict(width=16)))
    before=deepcopy(rec)
    assert s.per_fixture(rec,pre) and before==rec
    rec['extra']['failures']=1
    assert not s.per_fixture(rec,pre)
    rec['tests_pass']=True
    with pytest.raises(ValueError,match='verdict'):
        s.per_fixture(rec,pre)


def test_secondary_scores_and_safety(monkeypatch):
    monkeypatch.setattr(s,'interval',lambda *unused:{})
    rows=population()
    rows[0].update(passed=False,widths=dict(public=1,extra=2))
    for row in rows:
        if row['arm']=='D':
            row.update(tools=1,seconds=1,total=55,input=45,uncached=20,cached=25)
    assert s.summarize(rows,0)['met_all']
    assert not s.summarize(rows,0,True)['met_all']
    assert not s.summarize(rows,1)['met_all']
    rows[0]['bad_quotes']=1
    assert not s.summarize(rows,0)['met_all']


def test_public_trial_recounts_from_sealed_metadata():
    folder=s.DOCS/'trial'
    s.registration(folder,folder/'projects.json')
    report=s.read(folder/'comparison.json')
    assert s.recount(report['rows'],folder)==report
    assert len(report['rows'])==24 and len({r['repository'] for r in report['rows']})==6


def test_transfer_audit_bound_to_current_preflight(tmp_path):
    with pytest.raises(ValueError,match='missing or linked input'):
        s.registration(tmp_path,tmp_path/'projects.json')
    (tmp_path/'seal.json').write_bytes((s.DOCS/'trial/seal.json').read_bytes()+b' ')
    with pytest.raises(ValueError,match='artifact digest'):
        s.registration(tmp_path,tmp_path/'projects.json')
