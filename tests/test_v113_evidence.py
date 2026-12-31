"""The public audit must reject substitutions, including repaired preflights."""
import json
import shutil

import pytest

from tools.v113 import evidence
from tools.v113.alpha import rewrite
from tools.v113.guard import DOC, FIXTURES, controls, qualifications, screening
from tools.v113.snapshot import ROOT, frozen
from tools.v112.recount import digest, read


def test_maintenance_uses_the_immutable_induction_copy():
    name = 'tools/v113/induction.py'
    expected = read(DOC / 'solver.json')[name]
    assert digest(frozen(name, expected)) == expected != digest(ROOT / name)
    with pytest.raises(ValueError):
        frozen('../induction.py', expected)
    with pytest.raises(ValueError):
        frozen(name, '0' * 64)


def test_actual_published_cohorts_recount_without_private_data():
    assert evidence.audit() == read(DOC / 'evidence.json')


def test_substituting_a_later_qualification_fails():
    ticket = read(DOC / 'b-preflight.json')
    blocked = next(i for i, r in ticket['checks'].items() if r['profile'] == 'blocked')
    ticket['checks'][blocked] = next(r for r in ticket['checks'].values() if r['profile'] == 'strict')
    with pytest.raises(ValueError, match='first qualification'):
        qualifications('b', ticket, FIXTURES)


def test_owner_or_history_overlap_fails(tmp_path):
    for name in ('a', 'b', 'topology'):
        shutil.copy(DOC / f'{name}-preflight.json', tmp_path)
    audit = read(DOC / 'audit.json')
    repo = next(iter(audit['projects'].values()))['repo']
    audit['ownership']['published_repositories'].append(repo.split('/')[0] + '/other')
    (tmp_path/'audit.json').write_text(json.dumps(audit))
    with pytest.raises(ValueError, match='owner overlap'):
        screening(doc=tmp_path)


def test_comparator_mismatch_cannot_be_treated_as_tie(tmp_path):
    for path in DOC.glob('a-*.json'):
        shutil.copy(path, tmp_path)
    receipt = read(tmp_path/'a-parity.json')
    next(iter(receipt['rows'].values()))['status'] = 'DIFFERENT'
    (tmp_path/'a-parity.json').write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='baseline mismatch'):
        controls(doc=tmp_path)


def test_pair_order_is_bound_to_public_attempts():
    data = read(DOC/'rename.json')
    row = next(iter(data['pairs'].values()))['arms']['D192']
    row['attempted_sha256'].reverse()
    with pytest.raises(ValueError, match='paired attempts'):
        evidence.matched(data, read(DOC/'topology-ledger.json')['rows'])


def test_identifiers_do_not_include_directive_arguments_or_based_literal_digits():
    src = """`timescale 1 ns / 100 ps
`default_nettype none
module sample;
wire [7:0] ns;
assign ns = 8'hFE; // ns
endmodule
"""
    changed = rewrite(src, dict(ns='z0', ps='z1', none='z2', FE='z3', sample='z4'))
    assert changed == src.replace('sample', 'z4').replace('] ns;', '] z0;').replace('assign ns', 'assign z0')
