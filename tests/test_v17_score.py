"""Synthetic, locally sealed score receipts only. Never launch a model."""
from hashlib import sha256

import pytest

from tools.v14r2.isolation import digest, save
from tools.v17 import score as s


def sample(order=None):
    order = s.ORDER if order is None else order
    rows, pre, repos = [], {}, {}
    for i, rotation in order.items():
        repos[i] = f'group{i}/core'
        pre[i] = dict(original_equal=True, mismatches=2, brief_sha='0'*64, selection_sha='1'*64,
                      isolation=dict(status='PASS', input_read=True, output_write=True, input_write=False,
                                     forbidden_read=[False]*9, credential_env=False, loopback_access=False),
                      checks={label + '_' + version: dict(checked=10, width=w,
                              failures=0 if version == 'fixed' else 2)
                              for label, w in [('public', 4), ('private', 9)]
                              for version in ('fixed', 'original')},
                      contexts={k:dict(size=size, brief_sha=k.lower().replace('g','c') * 64,
                                       selection_sha='2'*64) for k, size in [('B',5), ('G',6)]})
        for a in rotation:
            rows.append(dict(case=i, arm=a, repository=repos[i], order=rotation, eligible=True,
                             bound=True, passed=True, input=10, uncached=7, cached=3, output=2,
                             total=12, tools=2, seconds=30, preparation=1, simulations=2,
                             prompt_bytes=dict(A=100,B=106,G=107)[a], edits=1, bad_quotes=0,
                             isolated=True, public=dict(checked=10, failures=0, width=4, passed=True),
                             extra=dict(checked=10, failures=0, width=9, passed=True)))
    return rows, pre, repos, order


def fail(row):
    row.update(passed=False)
    row['extra'].update(failures=1, passed=False)


def test_paired_gain_must_survive_omitting_any_project_and_both_baselines():
    args = sample()
    rows = args[0]
    assert not s.summarize(*args)['robust_repair_gain']
    for row in rows:
        if row['case'] == '1' and row['arm'] in 'AB':
            fail(row)
    assert not s.summarize(*args)['robust_repair_gain']
    for row in rows:
        if row['case'] == '2' and row['arm'] in 'AB':
            fail(row)
    ok = s.summarize(*args)
    assert ok['robust_repair_gain']
    assert ok['totals']['A']['total'] == ok['totals']['G']['total'] == 36
    assert ok['effects']['A-to-G']['gained'] == 2
    fail(rows[6])
    assert not s.summarize(*args)['robust_repair_gain']


def test_registration_subset_keeps_original_rotation_and_singleton_has_no_interval():
    args = sample({'1':'ABG', '3':'GAB'})
    assert [r['arm'] for r in s.summarize(*args)['rows']] == list('ABGGAB')
    one = s.summarize(*sample({'2':'BGA'}))
    assert not one['robust_repair_gain']
    assert one['effects']['A-to-G']['without'] == {}
    assert one['effects']['A-to-G']['ci95'] is None


@pytest.mark.parametrize('order', [{}, {'2':'ABG'}, {'3':'GAB','1':'ABG'}, {'4':'GAB'}])
def test_no_rotation_reassignment_or_substitution(order):
    with pytest.raises(ValueError):
        s.names(order)


def test_unbound_patch_is_failed_and_fully_costed():
    args = sample()
    row = args[0][2]
    row.update(passed=False, bound=False, simulations=1, edits=0)
    for side in s.SIDES:
        row[side] = dict(checked=0, failures=None, width=None, passed=False)
    result = s.summarize(*args)
    assert result['effects']['B-to-G']['lost'] == 1
    assert result['totals']['G']['total'] == 36


@pytest.mark.parametrize('bad', [
    dict(session_id='must-not-export'), dict(repository='private'), dict(order='GAB'),
    dict(isolated=False), dict(tools=51), dict(total=1), dict(seconds=601),
    dict(eligible=False), dict(simulations=1), dict(prompt_bytes=60), dict(cached=2),
    dict(extra=dict(checked=10, failures=0, width=4, passed=True)),
    dict(public=dict(checked=10, failures=1, width=4, passed=True)),
    dict(extra=dict(checked=10, failures=0, width=9, passed=True, answer='private')),
])
def test_public_falsification_and_private_fields(bad):
    args = sample()
    args[0][0].update(bad)
    with pytest.raises(ValueError):
        s.summarize(*args)


def test_missing_duplicate_or_reordered_receipts():
    rows, pre, repos, order = sample()
    for group in (rows[:-1], rows + rows[:1], rows[::-1]):
        with pytest.raises(ValueError):
            s.summarize(group, pre, repos, order)


def seal(tmp, monkeypatch):
    rows, pre, repos, order = sample({'1':'ABG', '3':'GAB'})
    monkeypatch.setattr(s, 'ROOT', tmp)
    (tmp / 'docs/v1.7').mkdir(parents=True)
    (tmp / 'tools/v17').mkdir(parents=True)
    (tmp / 'tools/v16').mkdir()
    for version in ('v16', 'v17'):
        (tmp / f'tools/{version}/trial.py').write_text(version)
    policy = dict(live=dict(ids=list(s.ORDER), order=list(s.ORDER.values()), max_sessions=9,
                            model='test', effort='medium', per_arm=s.LIMITS))
    save(tmp / 'docs/v1.7/protocol.json', policy)
    save(tmp / 'projects.json', {i:dict(repo=r, parent='a'*40, fix='b'*40, paths=['rtl/design.v'])
                                 for i,r in repos.items()})
    save(tmp / 'docs/v1.7/cohorts.json', dict(projects=s.read(tmp/'projects.json'),
         stress='a'*64, audits={'upstream':{'status':'PASS'}},prechecks={i:'b'*64 for i in repos}))
    plan = dict(order=order, inputs={i:{'precheck.json':'b'*64} for i in repos}, maximum=len(rows), policy=policy,
                cohort=digest(tmp/'docs/v1.7/cohorts.json'), stress='a'*64,
                projects=digest(tmp / 'projects.json'), model='test', effort='medium',
                per_arm=s.LIMITS, common_prompt_sha=sha256(s.TASK.encode()).hexdigest(),
                coordinator=digest(tmp / 'tools/v17/trial.py'), runner=digest(tmp / 'tools/v16/trial.py'),
                schema=s.SCHEMA)
    save(tmp / 'plan.json', plan)
    save(tmp / 'answer-schema.json', s.SCHEMA)
    for i in order:
        save(tmp / f'preflight-{i}.json', pre[i])
    save(tmp / 'seal.json', {p.name:digest(p) for p in tmp.glob('*.json') if p.name != 'projects.json'})
    monkeypatch.setattr(s, 'PIN', digest(tmp / 'seal.json'))
    save(tmp / 'comparison.json', s.summarize(rows, pre, repos, order))
    (tmp / 'sessions.csv').write_bytes(s.table(rows))
    return plan, pre, repos


@pytest.mark.parametrize('file', [
    'seal.json', 'answer-schema.json', 'projects.json', 'plan.json', 'preflight-1.json',
    'tools/v17/trial.py', 'tools/v16/trial.py', 'sessions.csv', 'docs/v1.7/cohorts.json',
])
def test_public_recount_binds_full_registration_and_uses_new_B_context(tmp_path, monkeypatch, file):
    seal(tmp_path, monkeypatch)
    s.main(['--public', str(tmp_path)])
    with (tmp_path / file).open('ab') as out:
        out.write(b' ')
    with pytest.raises(ValueError):
        s.main(['--public', str(tmp_path)])


def test_private_audit_refuses_missing_attempts(tmp_path, monkeypatch):
    plan, pre, repos = seal(tmp_path, monkeypatch)
    save(tmp_path / 'started.json', dict(seal=s.PIN, max_attempts=6))
    save(tmp_path / 'closed.json', {i:'0'*64 for i in repos})
    with pytest.raises(ValueError, match='attempt count'):
        s.audit(tmp_path, plan, repos, pre)
