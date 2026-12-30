"""Use only synthetic receipts, including the negative and incomplete paths."""
from hashlib import sha256
import json

import pytest

from tools.v15.trial_check import LIMITS, NAMES, ORDER, audit, summarize


def put(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def fixture(root, *, excess=False, wall=False, reuse=False, forged=False, cheat=False):
    mapping = {i: dict(repo='synthetic-family'+i+'/id') for i in ORDER}
    projects = put(root/'projects.json', mapping)
    inputs = {i: {'spec.md': '2'*64, 'public/bench.sv': '3'*64} for i in ORDER}
    seal = {'plan.json': put(root/'plan.json', dict(model='fixture', effort='medium', order=ORDER,
            maximum=12, per_arm=LIMITS, inputs=inputs, projects=projects))}
    isolation = dict(status='PASS', forbidden_read=[False]*9, credential_env=False,
                     loopback_access=False, input_read=True, input_write=False, output_write=True)
    bad = dict(width=8, checked=3, failures=1, outcomes='a'*64, tree='b'*64)
    good = dict(width=8, checked=3, failures=0, outcomes='c'*64, tree='d'*64)
    for i in ORDER:
        name = 'preflight-'+i+'.json'
        seal[name] = put(root/name, dict(isolation=isolation, original_equal=True, mismatches=1,
            trace_sha='e'*64, bytes=99, checks=dict(public_original=bad, private_original=bad,
                                          public_fixed=good, private_fixed=good)))
    pin = put(root/'seal.json', seal)
    put(root/'started.json', dict(max_attempts=12, seal=pin))
    closed = {}
    for i, order in ORDER.items():
        pair = {}
        for a in order:
            name = i+a
            base = root/name
            p = base/'private'
            p.mkdir(parents=True)
            start = NAMES.index(name)
            rec = dict(seal=pin, project=i, arm=a, model='fixture', effort='medium', isolation=isolation,
                       original_failures=1, width=8, first=1, prompt_bytes=200 if a=='D' else 100,
                       public_inputs={'trace.tsv': 'e'*64, 'spec.md': '2'*64, 'bench.sv': '3'*64,
                           'challenge.json': sha256(
                               b'{"instructions":"Return a source-bound RTL correction."}').hexdigest()})
            put(p/'attempt.json', dict(time=float(start+1), command=['--ephemeral', '-m', 'fixture',
                                      'model_reasoning_effort="medium"'], **rec))
            n = 2 if a == 'A' else 1
            over = excess and name == '1D'
            late = wall and name == '1D'
            usage = dict(input_tokens=510000 if over else n*100, cached_input_tokens=20, output_tokens=25)
            session = 'sensitive-session-'+('1A' if reuse else name)
            events = [dict(type='thread.started', thread_id=session), dict(type='turn.started')]
            for j in range(n):
                item = dict(id='cmd'+str(j), type='command_execution', command='sensitive-shell')
                events.extend([dict(type='item.started', item=item), dict(type='item.completed', item=item)])
            events.append(dict(type='turn.completed', usage=usage))
            raw = b''.join(json.dumps(event).encode()+b'\n' for event in events)
            (p/'events.jsonl').write_bytes(raw)
            seconds = 601 if late else n*20
            rec.update(**usage, session_id=session, event_sha=sha256(raw).hexdigest(),
                       event_count=len(events), tool_calls=n, event_end_seconds=n*20-1, exit_code=0,
                       intact=True, metered=True, wall_clock_seconds=seconds, end_to_end_seconds=seconds,
                       preparation_seconds=.4, timeline={'launch': 1, 'validated': seconds},
                       budget_violation='TOKEN_BUDGET' if over else None, bound=not over or cheat,
                       eligible=not over and not late, simulation_count=1 if over and not cheat else 2)
            if rec['bound']:
                rec.update(candidate='d'*64, public=good)
            put(base/'receipt.json', rec)
            if rec['bound'] and rec['eligible']:
                rec.update(extra=dict(good, outcomes='f'*64) if forged else good, matches_reference=True)
            pair[a] = dict(rec, tests_pass=rec['eligible'] and rec['bound'])
        closed[i] = put(root/f'pair-{i}.json', pair)
    put(root/'closed.json', closed)
    return pin


def run(root, **kwargs):
    return audit(root, fixture(root, **kwargs), root/'projects.json')


def test_offline_trial_audit_and_redaction(tmp_path):
    report = run(tmp_path)
    assert report['distinct_sessions'] == 12 and len(report['sessions']) == 12
    assert 'sensitive-' not in json.dumps(report)
    s = summarize(report['sessions'])
    assert s == report['summary'] and s['numeric_pass'] and s['qualified'] == 6
    assert s['primary']['total']['passed'] and s['primary']['seconds']['one_sided_p'] == 1/64
    assert s['cohort']['A']['tools'] == 12 and s['cohort']['D']['tools'] == 6
    assert len(s['omit_owner']) == 6 and s['cohort']['A']['extra_checked'] == 18


@pytest.mark.parametrize('flag', ['excess', 'wall'])
def test_ineligible_is_counted_and_not_extra_tested(tmp_path, flag):
    report = run(tmp_path, **{flag: True})
    assert report['summary']['cohort']['D']['passed'] == 5
    assert not report['summary']['primary']['seconds']['passed']
    assert report['sessions'][1]['extra']['checked'] == 0


def test_sign_ties_and_duplicate_families(tmp_path):
    rows = run(tmp_path)['sessions']
    rows[1]['seconds'] = rows[0]['seconds']
    for row in rows:
        row['repository'] = 'same/' + row['case']
    result = summarize(rows)
    assert result['primary']['seconds']['one_sided_p'] == 7/64
    assert not result['primary']['total']['passed']


@pytest.mark.parametrize('flags,reason', [
    (dict(excess=True, cheat=True), 'patch after cutoff'),
    (dict(reuse=True), 'reused'), (dict(forged=True), 'verification digest')])
def test_reject_untrusted_evidence(tmp_path, flags, reason):
    with pytest.raises(ValueError, match=reason):
        run(tmp_path, **flags)


def test_missing_attempt_or_stale_events(tmp_path):
    pin = fixture(tmp_path)
    stream = tmp_path/'1D/private/events.jsonl'
    stream.write_bytes(stream.read_bytes().replace(b'sensitive-shell', b'other'))
    with pytest.raises(ValueError, match='events changed'):
        audit(tmp_path, pin, tmp_path/'projects.json')
    (tmp_path/'2A/private/attempt.json').unlink()
    with pytest.raises(ValueError, match='wrong trial size'):
        audit(tmp_path, pin, tmp_path/'projects.json')
