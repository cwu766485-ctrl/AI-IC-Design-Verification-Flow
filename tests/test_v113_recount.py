"""Independent ledger fixtures for the V1.13 offline recount."""
from copy import deepcopy
import csv
from hashlib import sha256
import io
import json

import pytest

from tools.v113 import recount

FIRST = '1' * 64
WINNER = '2' * 64
TREE = '3' * 64


def controls():
    return dict(profile='strict', probe_agreement=True, forward_errors=0,
                checks={suite: dict(fixed_errors=0, original_errors=1, points=8, width=4)
                        for suite in recount.prior.SUITES})


def case(*, winning=False, extra_failure=False):
    trials = {FIRST: dict(status='FAIL', files=1, lines=1, simulations=1, tree=TREE, errors=1)}
    extra, arms, accounting = {}, {}, {}
    if winning:
        trials[WINNER] = dict(trials[FIRST], status='PASS', errors=0)
        extra[WINNER] = {suite: dict(passed=True, checked=8, original_failed=1,
                                     mismatches=0, width=4, outcomes=TREE)
                         for suite in ('private', 'stress')}
        if extra_failure:
            extra[WINNER]['stress'].update(mismatches=1, passed=False)
    for arm in recount.ARMS:
        selected = WINNER if arm == 'D' and winning else None
        kinds = {FIRST: 'guard'}
        if selected:
            kinds[WINNER] = 'infer-guard'
        decision = dict(attempts=list(kinds), kinds=kinds, blocked=0, proxy_pairs=0,
                        status='UNIQUE' if selected else 'UNKNOWN', selected=selected, passing=int(bool(selected)))
        arms.update({f'{arm}{cap}': deepcopy(decision) for cap in recount.CAPS})
        accounting[arm] = dict(simulations=1 + len(kinds),
                               proxy=dict(single=0, fit=0, invalid=0), generation={})
    return dict(profile='strict', arms=arms, accounting=accounting,
                trials=trials, channels=dict.fromkeys(recount.ARMS['D'], 1),
                errors={}, simulations=1 + len(trials), extra=extra)


def dump(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')
    return recount.prior.digest(path)


def seal_fixture(doc, group, records):
    rows, ticket = {}, dict(projects={}, checks={}, files={})
    for num, project, row in records:
        uid = f'{num:016x}'
        rows[uid] = row
        ticket['projects'][uid] = project
        ticket['checks'][uid] = {'profile': 'blocked'} if row.get('error') == 'PREFLIGHT_BLOCKED' else controls()
        for suite in recount.prior.SUITES:
            name = f'{uid}/{suite}/bench.sv'
            ticket['files'][name] = sha256(name.encode()).hexdigest()
    preflight = dump(doc / f'{group}-preflight.json', ticket)
    seal = dict(decisions=dict.fromkeys(rows, TREE), preflight=preflight,
                launcher=sha256(recount.WORKER.encode()).hexdigest(),
                **{k: recount.prior.digest(doc / f'{k}.json')
                   for k in ('solver', 'baseline', 'protocol', 'audit')})
    pinned = dump(doc / f'{group}-seal.json', seal)
    dump(doc / f'{group}-ledger.json', dict(rows=rows, seal=pinned))


@pytest.fixture
def receipts(tmp_path):
    for k in ('solver', 'baseline', 'protocol', 'audit'):
        dump(tmp_path / f'{k}.json', {'key': k})
    for group, start in (('a', 1), ('b', 5)):
        records = [(i, dict(kind='natural', repo=f'{group}-owner-{i}/rtl'),
                    {'error': 'PREFLIGHT_BLOCKED'} if i == 8 else case(winning=i in (1, 5)))
                   for i in range(start, start + 4)]
        seal_fixture(tmp_path, group, records)
    seal_fixture(tmp_path, 'topology', [
        (9, dict(kind='synthetic', repo='pair-a/rtl', variant='named'), case(winning=True)),
        (10, dict(kind='synthetic', repo='pair-a/rtl', variant='anonymous'), case(winning=True, extra_failure=True)),
        (11, dict(kind='synthetic', repo='pair-b/rtl', variant='named'), case(winning=True)),
        (12, dict(kind='synthetic', repo='pair-b/rtl', variant='anonymous'), case(winning=True)),
    ])
    return tmp_path


def test_recount_keeps_blocked_and_does_not_pool_pairs(receipts):
    summary, cases = recount.recount(receipts)
    table = list(csv.DictReader(io.StringIO(cases)))
    report = json.loads(summary)
    natural, topology = report['natural'], report['topology']
    assert (natural['n'], natural['blocked'], topology['n'], topology['representations']) == (8, 1, 2, 4)
    assert len(table) == 8 * 12
    blocked = [r for r in table if r['outcome'] == 'preflight_blocked']
    assert len(blocked) == 8 and all(row['verified'] == '0' for row in blocked)

    delta = natural['deltas']['DA192']
    assert (delta['wins'], delta['ties'], delta['losses']) == (2, 6, 0)
    assert delta['min_leave_one_family_out_pp'] == pytest.approx(100 / 7)
    assert delta['family_sign']['exact_two_sided_p'] == .5
    assert natural['statistical_gate'] and not natural['stronger_statistical_evidence']

    arm = topology['arms']['D192']
    assert (arm['passed'], arm['verified_representations'], arm['novel_public_passes'],
            arm['novel_verified']) == (1, 3, 4, 3)
    assert arm['new_channels']['induction'] == dict(attempts=4, public_passes=4, verified=3,
                                                     novel_attempts=4, novel_public_passes=4, novel_verified=3)
    assert arm['naming'] == dict(named=2, anonymous=1, named_only=1, anonymous_only=0,
                                 discordant=1, named_minus_anonymous_pp=50)
    assert arm['outcomes'] == {'verified': 3, 'extra_mismatch': 1}


def test_statistical_gate_respects_eight_owner_minimum(receipts):
    rows, ticket = recount.load_group(receipts, 'b')
    uid = '0000000000000008'
    rows.pop(uid)
    ticket['projects'].pop(uid)
    ticket['checks'].pop(uid)
    inputs = {'a': recount.load_group(receipts, 'a'), 'b': (rows, ticket)}
    writer = csv.DictWriter(io.StringIO(), recount.CSV_FIELDS)
    result = recount.summarize('natural', ('a', 'b'), inputs, writer)
    assert result['deltas']['DA192']['wins'] == 2 and result['n'] == 7
    assert not result['statistical_gate']


def test_positive_net_with_one_regression_fails_gate(receipts):
    rows, ticket = recount.load_group(receipts, 'a')
    uid = '0000000000000002'
    row = case(winning=True)
    for cap in recount.CAPS:
        row['arms'][f'A{cap}'], row['arms'][f'D{cap}'] = row['arms'][f'D{cap}'], row['arms'][f'A{cap}']
    row['accounting']['A'], row['accounting']['D'] = row['accounting']['D'], row['accounting']['A']
    for cap in recount.CAPS:
        row['arms'][f'A{cap}']['kinds'][WINNER] = 'guard'
    recount.validate_row(row, controls())
    rows[uid] = row
    inputs = {'a': (rows, ticket), 'b': recount.load_group(receipts, 'b')}
    writer = csv.DictWriter(io.StringIO(), recount.CSV_FIELDS)
    result = recount.summarize('natural', ('a', 'b'), inputs, writer)
    delta = result['deltas']['DA192']
    assert (delta['wins'], delta['losses'], delta['gain_pp']) == (2, 1, 12.5)
    assert not result['statistical_gate']


@pytest.mark.parametrize('change, message', [
    ('proxy', 'attempt budget'),
    ('prefix', 'non-nested budgets'),
    ('selected', 'unjustified selection'),
    ('extra', 'inconsistent extra verdict'),
    ('scope', 'trial union'),
    ('inactive', 'attempt from inactive channel'),
    ('shared', 'shared trajectory drift'),
])
def test_invalid_attempt_and_selection_metadata(change, message):
    row = case(winning=True)
    if change == 'proxy':
        row['arms']['D24']['proxy_pairs'] = 65
    elif change == 'prefix':
        row['arms']['D24']['attempts'].reverse()
    elif change == 'selected':
        row['arms']['D192']['selected'] = FIRST
    elif change == 'extra':
        row['extra'][WINNER]['stress']['width'] += 1
    elif change == 'scope':
        row['trials']['a' * 64] = row['trials'][FIRST]
    elif change == 'inactive':
        for cap in recount.CAPS:
            row['arms'][f'A{cap}']['kinds'][FIRST] = 'transfer-progress'
    elif change == 'shared':
        row['channels']['transactions'] = 0
    with pytest.raises(ValueError, match=message):
        recount.validate_row(row, controls())


def test_channel_failure_follows_arms_and_preserves_order():
    row = case()
    for name, error in (('induction', 'ValueError'), ('transactions', 'RuntimeError')):
        del row['channels'][name]
        row['errors'][name] = error
    for arm, error in (('B', 'ValueError'), ('C', 'RuntimeError'), ('D', 'ValueError')):
        del row['accounting'][arm]
        for cap in recount.CAPS:
            row['arms'][f'{arm}{cap}'] = {'error': error}
    recount.validate_row(row, controls())
    row['arms']['D192']['error'] = 'RuntimeError'
    with pytest.raises(ValueError, match='lost channel failure'):
        recount.validate_row(row, controls())


def test_structural_failure_also_blocks_a192():
    row = case()
    del row['channels']['structural']
    row['errors']['structural'] = 'ValueError'
    with pytest.raises(ValueError, match='lost channel failure'):
        recount.validate_row(row, controls())
    row['arms'] = {key: {'error': 'ValueError'} for key in recount.KEYS}
    row.update(trials={}, accounting={}, simulations=1)
    recount.validate_row(row, controls())


@pytest.mark.parametrize('file', ['baseline', 'audit', 'solver', 'protocol'])
def test_roster_rejects_drift_in_pinned_inputs(receipts, file):
    dump(receipts / f'{file}.json', {})
    with pytest.raises(ValueError, match='receipt drift'):
        recount.load_group(receipts, 'a')


def test_cli_writes_and_rechecks_snapshots(receipts, monkeypatch):
    monkeypatch.setattr(recount, 'DOC', receipts)
    recount.main(['--write'])
    recount.main([])
    (receipts / 'cases.csv').write_text('', encoding='utf-8')
    with pytest.raises(SystemExit):
        recount.main([])
