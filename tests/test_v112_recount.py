"""Regression tests for independent recount of published evidence."""
from copy import deepcopy
import csv
import io
import json
import shutil
import sys

import pytest

from tools.v112 import recount


def test_all_scored_cohorts_and_failure_denominator():
    summary, cases = recount.recount()
    report = json.loads(summary)
    expected = {
        'natural': (10, 10, [1, 1, 1, 1]),
        'replication': (9, 9, [1, 1, 1, 1]),
        'injected': (4, 4, [0, 0, 0, 0]),
        'topology': (7, 14, [1, 1, 1, 1]),
        'development': (4, 8, [1, 3, 2, 4]),
    }
    table = list(csv.DictReader(io.StringIO(cases)))
    for cohort, (n, variants, passed) in expected.items():
        counts = report[cohort]
        assert (counts['n'], counts['representations']) == (n, variants)
        assert [counts['arms'][f'{arm}192']['passed'] for arm in 'ABCD'] == passed
        assert len([r for r in table if r['cohort'] == cohort]) == 8 * variants
    assert report['natural']['worker_errors'] == 1
    failures = [r for r in table if r['cohort'] == 'natural' and r['status'] == 'RuntimeError']
    assert len(failures) == 8 and all(r['verified'] == '0' for r in failures)
    assert report['natural']['distributed_gain'] is False
    assert report['replication']['distributed_gain'] is False
    assert report['replication']['channel_errors']['structural'] == 1
    assert len(table) == 360
    contrast = report['development']['deltas']['DA192']
    assert (contrast['wins'], contrast['ties'], contrast['losses']) == (3, 1, 0)
    assert contrast['family_sign']['exact_two_sided_p'] == .25
    assert contrast['min_leave_one_family_out_pp'] == pytest.approx(200 / 3)


def test_one_verified_representation_cannot_win_a_pair():
    rows, ticket = recount.load_group(recount.DOC, 'topology')
    uid = next(uid for uid, info in ticket['projects'].items()
               if info['variant'] == 'anonymous' and rows[uid]['extra'])
    patch = rows[uid]['arms']['A192']['selected']
    rows[uid]['extra'][patch]['private'].update(passed=False, mismatches=1)
    project = ticket['projects'][uid]['repo']
    partner = next(i for i, p in ticket['projects'].items()
                   if p['repo'] == project and p['variant'] == 'named')
    proposal = recount.summarize('topology', ('topology',), {'topology': (rows, ticket)},
                                 csv.writer(io.StringIO()), {project: (project, (partner, uid))})
    result = proposal['arms']['A192']
    assert result['passed'] == 0
    assert result['naming'] == {'named': 1, 'anonymous': 0, 'discordant': 1}


def test_tied_minimum_requires_complete_proof_in_attempt_order():
    tried = ['a', 'b', 'c', 'd']
    trials = {h: dict(status='PASS', lines=1 if h != 'a' else 2) for h in tried}
    proof = dict(version=1, candidates=3, members=['b', 'c', 'd'], status='PROVED',
                 reason='COMPARED_LOCAL_SEMANTICS', sites=1,
                 proofs=[dict(equivalent=True, evaluations=16, method='COMPLETE_FOUR_STATE_DOMAIN')])
    arm = dict(attempts=tried, kinds=dict.fromkeys(tried, 'guard'), passing=4, blocked=0,
               proxy_pairs=0, status='EQUIVALENT', selected='b', proof=proof)
    assert recount.validate_arm(arm, trials, 24) == tried
    for changes in (dict(members=['b', 'c']), dict(members=['c', 'b', 'd']), dict(proofs=[])):
        with pytest.raises(ValueError):
            recount.validate_arm(dict(arm, proof=dict(proof, **changes)), trials, 24)
    with pytest.raises(ValueError, match='unjustified selection'):
        recount.validate_arm(dict(arm, selected='a'), trials, 24)


@pytest.mark.parametrize('change, error', [
    ('proxy', 'attempt budget'),
    ('prefix', 'non-nested budgets'),
    ('shortened-prefix', 'non-nested budgets'),
    ('signature', 'invalid trial signature'),
    ('trial-union', 'trial union'),
    ('extra', 'inconsistent extra verdict'),
])
def test_row_tampering_rejected(change, error):
    rows, ticket = recount.load_group(recount.DOC, 'a')
    uid = next(uid for uid, row in rows.items() if row['extra'])
    row = deepcopy(rows[uid])
    short = row['arms']['A24']
    if change == 'proxy':
        short['proxy_pairs'] = 65
    elif change == 'prefix':
        short['attempts'][0], short['attempts'][1] = short['attempts'][1], short['attempts'][0]
    elif change == 'shortened-prefix':
        del short['kinds'][short['attempts'].pop()]
    elif change == 'signature':
        row['trials']['bad'] = next(iter(row['trials'].values()))
    elif change == 'trial-union':
        row['trials']['0' * 64] = next(iter(row['trials'].values()))
    else:
        next(iter(row['extra'].values()))['private']['width'] += 1
    with pytest.raises(ValueError, match=error):
        recount.validate_row(row, ticket['checks'][uid])


def test_blocked_case_must_be_retained():
    ticket = {'profile': 'blocked'}
    recount.validate_row({'error': 'PREFLIGHT_BLOCKED'}, ticket)
    with pytest.raises(ValueError, match='blocked case changed'):
        recount.validate_row({'error': 'SKIPPED'}, ticket)


def test_structural_channel_failures_affect_replication_arms_only():
    rows, ticket = recount.load_group(recount.DOC, 'a')
    uid = next(iter(rows))
    row = rows[uid]
    row['channels']['structural'] = 0
    recount.validate_row(row, ticket['checks'][uid], replication=True)
    with pytest.raises(ValueError, match='channel drift'):
        recount.validate_row(row, ticket['checks'][uid])
    del row['channels']['structural']
    row['errors']['structural'] = 'ValueError'
    with pytest.raises(ValueError, match='lost channel failure'):
        recount.validate_row(row, ticket['checks'][uid], replication=True)
    for arm in 'CD':
        del row['accounting'][arm]
        for cap in recount.CAPS:
            row['arms'][f'{arm}{cap}'] = {'error': 'ValueError'}
    recount.validate_row(row, ticket['checks'][uid], replication=True)


def test_seal_and_complete_roster_verified(tmp_path):
    for name in ('a-preflight.json', 'a-seal.json', 'a-ledger.json', 'solver.json', 'protocol.json'):
        shutil.copyfile(recount.DOC / name, tmp_path / name)
    recount.load_group(tmp_path, 'a')
    path = tmp_path / 'a-ledger.json'
    ledger = recount.read(path)
    seal = ledger['seal']
    ledger['seal'] = '0' * 64
    path.write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match='receipt drift'):
        recount.load_group(tmp_path, 'a')
    ledger['seal'] = seal
    ledger['rows'].popitem()
    path.write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match='incomplete roster'):
        recount.load_group(tmp_path, 'a')


def test_duplicate_receipt_fields_and_missing_replication_ledger(tmp_path):
    path = tmp_path / 'a-ledger.json'
    path.write_text('{"rows":{},"rows":{}}')
    with pytest.raises(ValueError, match='duplicate field'):
        recount.read(path)
    shutil.copyfile(recount.DOC / 'solver.json', tmp_path / 'solver.json')
    (tmp_path / 'ra-ledger.json').write_text('{}')
    with pytest.raises(ValueError, match='incomplete replication ledgers'):
        recount.recount(tmp_path)


def test_historical_blob_digest_must_match_the_sealed_ticket():
    _, ticket = recount.load_group(recount.DOC, 'b')
    blobs = recount.read(recount.DOC / 'b-blobs.json')
    recount.validate_blobs(blobs, ticket)
    next(iter(next(iter(blobs.values()))['fix'].values()))['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='historical blob mismatch'):
        recount.validate_blobs(blobs, ticket)



def test_missing_cross_audit_cannot_be_hidden_by_passing_history(tmp_path):
    audit = recount.read(recount.DOC / 'audit.json')
    rows = {group: recount.load_group(recount.DOC, group) for group in ('a', 'b')}
    name = next(name for name in audit['checks'] if name != 'history')
    del audit['checks'][name]
    (tmp_path / 'audit.json').write_text(json.dumps(audit))
    with pytest.raises(ValueError, match='incomplete cross-audit'):
        recount.validate_owners(tmp_path, ('a', 'b'), rows, 'audit.json', 188, 'natural')


def test_replication_solver_keeps_exact_original_source_digests(tmp_path):
    original = recount.read(recount.DOC / 'solver.json')
    (tmp_path / 'solver.json').write_text(json.dumps(original))
    updated = dict(original)
    modules = ('tools/v112/replica.py', 'tools/v112/structural.py')
    updated.update({name: recount.digest(recount.ROOT / name) for name in modules})
    manifest = tmp_path / 'solver-r2.json'
    manifest.write_text(json.dumps(updated))
    recount.validate_solver(tmp_path, replication=True)
    updated['tools/v112/search.py'] = '0' * 64
    manifest.write_text(json.dumps(updated))
    with pytest.raises(ValueError, match='replication changed the original solver'):
        recount.validate_solver(tmp_path, replication=True)

def test_published_snapshots_are_checked_without_regeneration(tmp_path, monkeypatch):
    monkeypatch.setattr(recount, 'DOC', tmp_path)
    monkeypatch.setattr(recount, 'recount', lambda: ('{}\n', 'cohort,project\n'))
    monkeypatch.setattr(sys, 'argv', ['recount', '--write'])
    recount.main()
    monkeypatch.setattr(sys, 'argv', ['recount'])
    recount.main()
    cases = tmp_path / 'cases.csv'
    cases.write_text('drift\n')
    with pytest.raises(SystemExit) as error:
        recount.main()
    assert error.value.code == 1 and cases.read_text() == 'drift\n'


def test_scored_workers_use_original_bytes(tmp_path):
    from tools.v112.freeze import install
    from tools.v112.snapshot import scored_source

    for source in ('solver.json', 'solver-r2.json'):
        root = tmp_path / source
        install(root, source=source)
        hashes = recount.read(recount.DOC / source)
        assert {str(p.relative_to(root)): recount.digest(p)
                for p in root.rglob('*') if p.is_file()} == hashes
    for rel in ('tools/v112/resource.py', 'tools/v112/structural.py'):
        assert recount.digest(recount.ROOT / rel) != hashes[rel]
        with pytest.raises(ValueError, match='drift'):
            scored_source(rel, '0' * 64)
    with pytest.raises(ValueError, match='boundary'):
        scored_source('../outside', 'f' * 64)


def test_public_attribution_and_first_qualification():
    from tools.v112.diagnostics import diagnostics

    stats = diagnostics()
    assert stats == recount.read(recount.DOC / 'diagnostics.json')
    assert stats['baseline_parity'] == {'MATCH': 44, 'BOTH_ERROR': 1}
    assert stats['structural']['D192'] == dict(attempted=70, absent_from_baseline=65,
                                               public_pass=2, new_public_pass=1,
                                               selected=0, verified=0)
    conservative = stats['replication_initial_blocked_as_zero']
    assert conservative['n'] == 9 and set(conservative['passed'].values()) == {0}


def test_frozen_replay_does_not_overwrite_receipts(tmp_path):
    from tools.v112.evaluate import receipt_output

    path = tmp_path / 'receipt.json'
    receipt_output(path, {'trial': 1}, False)
    before = path.read_bytes()
    receipt_output(path, {'trial': 1}, True)
    with pytest.raises(ValueError):
        receipt_output(path, {'trial': 2}, True)
    with pytest.raises(FileExistsError):
        receipt_output(path, {'trial': 2}, False)
    assert path.read_bytes() == before


def test_cli_stops_on_malformed_ast(tmp_path, monkeypatch):
    from tools.v112 import __main__ as cli

    def fail(*args):
        raise AttributeError('invalid expression')

    monkeypatch.setattr(cli, 'record', fail)
    out = tmp_path / 'result'
    with pytest.raises(SystemExit) as error:
        cli.main(['--packet', str(tmp_path / 'public'), '--out', str(out)])
    assert error.value.code == 1 and not (out / 'proposal.json').exists()
    assert recount.read(out / 'analysis-error.json') == dict(status='ERROR', error='AttributeError')
