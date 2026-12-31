"""Check binding and both fixture-specific comparisons without launching any simulations."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from tools.v14r2.spectrum import encoded
from tools.v14r5.packet import apply_answer as legacy, identity
from tools.v161.repair import apply_answer, validation, verified


@pytest.fixture()
def project(tmp_path):
    (tmp_path / 'case.json').write_text(json.dumps(dict(
        files=['core.sv'], headers=['types.svh'], top='core', observe='r', expected=[0, 1])))
    (tmp_path / 'core.sv').write_bytes(
        b'module core(input a, output r);\r\n\r\n \t\r\n  assign r = !a;\r\nendmodule')
    (tmp_path / 'types.svh').write_bytes(b'// options\n\n')
    (tmp_path / 'bench.sv').write_bytes(b'module tb; endmodule\n')
    return tmp_path


def patch(**update):
    edit = dict(file='core.sv', line=2, before='', after='wire tmp = a;')
    edit.update(update)
    return dict(root_cause='test', edits=[edit])


def test_blank_line_binds_by_original_coordinate_only(project):
    a = patch()
    a['edits'] += [patch(line=3, after='wire aux = tmp;\nwire q = aux;')['edits'][0],
                   patch(line=4, before='assign r = !a;', after='assign r = q;')['edits'][0]]
    before = deepcopy(a)
    with pytest.raises(ValueError, match='source mismatch'):
        legacy(project, a)
    assert apply_answer(project, a) == identity(project)
    assert a == before
    assert (project/'core.sv').read_bytes() == (
        b'module core(input a, output r);\r\nwire tmp = a;\r\n \twire aux = tmp;\n'
        b'wire q = aux;\r\n  assign r = q;\r\nendmodule')


def test_same_number_in_other_file_is_allowed(project):
    answer = patch()
    answer['edits'] += patch(file='types.svh', after='// valid declaration point')['edits']
    apply_answer(project, answer)
    assert (project / 'types.svh').read_text() == '// options\n// valid declaration point\n'


def test_legacy_nonblank_output_is_byte_identical(project, tmp_path_factory):
    folder = tmp_path_factory.mktemp('legacy')
    for path in project.iterdir():
        (folder / path.name).write_bytes(path.read_bytes())
    answer = patch(line=4, before='assign r = !a;', after='assign r = $signed(a);')
    assert legacy(folder, answer) == apply_answer(project, answer)


@pytest.mark.parametrize('changes', [
    dict(line=True), dict(line=-1), dict(line=6), dict(line=4), dict(before='foo'),
    dict(before='\n'), dict(after=' '), dict(after='\r'), dict(after='a' * 4097),
    dict(file='bench.sv'), dict(file='case.json'), dict(file='../core.sv'), dict(file='other.sv'),
    dict(after='`include "anything.sv"'), dict(after='initial begin end'),
    dict(after='$finish;'), dict(after='force q = 1;'), dict(after='module new;'),
    dict(after='bind x y;'), dict(after='import foo;'),
])
def test_reject_out_of_scope_or_mismatching_blank(project, changes):
    original = identity(project)
    with pytest.raises(ValueError):
        apply_answer(project, patch(**changes))
    assert identity(project) == original


def test_bad_anchor_in_other_file_never_partially_applies(project):
    original = identity(project)
    a = patch()
    a['edits'] += patch(file='types.svh', line=1)['edits']
    with pytest.raises(ValueError, match='source mismatch'):
        apply_answer(project, a)
    assert identity(project) == original


def test_overlapping_edits_rejected_even_if_first_insert_makes_second_match(project):
    answer = patch()
    answer['edits'] += patch(before='wire tmp = a;', after='wire tmp = 1;')['edits']
    with pytest.raises(ValueError, match='ambiguous line'):
        apply_answer(project, answer)


def result(width, values=(0, 1)):
    return dict(width=width, checked=len(values), failures=0,
                outcomes=sha256(encoded(values)).hexdigest())


def trial():
    pre = dict(checks=dict(public_fixed=result(8), private_fixed=result(16, (0, 2, 1))))
    rec = dict(bound=True, eligible=True,
               public=result(8), extra=result(16, (0, 2, 1)))
    return rec, pre


def test_fixture_widths_can_differ():
    rec, pre = trial()
    assert verified(rec, pre)
    rec['extra']['width'] = 8
    assert not verified(rec, pre)


@pytest.mark.parametrize('changes', [
    dict(failures=1), dict(checked=1), dict(outcomes='f' * 64), dict(width=2),
])
def test_false_positives_rejected(changes):
    rec, pre = trial()
    for key in ('public', 'extra'):
        candidate = deepcopy(rec)
        candidate[key].update(changes)
        assert not verified(candidate, pre)


def test_error_and_budget_fail_closed():
    rec, pre = trial()
    assert not verified(dict(rec, eligible=False), pre)
    assert not verified(dict(rec, bound=False), pre)
    assert not verified(dict(rec, public=dict(error='timeout')), pre)
    with pytest.raises(ValueError, match='ambiguous result'):
        validation(dict(result(8), error='invalid'), result(8))


@pytest.mark.parametrize('changes', [
    dict(failures=1), dict(checked=0), dict(checked=True), dict(width=False), dict(width=4097),
    dict(outcomes='absent'), dict(error='no reference'),
])
def test_untrusted_reference_rejected(changes):
    with pytest.raises(ValueError):
        validation(result(1), dict(result(1), **changes))


def test_public_replay_accounting_matches_previously_unbound_count():
    root = Path(__file__).resolve().parents[1] / 'docs'
    report = json.loads((root / 'v1.6.1/replay.json').read_bytes())
    old = json.loads((root / 'v1.6/trial/comparison.json').read_bytes())
    assert report['source_seal'] == old['seal'] and report['new_sessions'] == 0
    assert len(report['submissions']) == len(old['rows']) == 24
    used = 0
    for row, raw in zip(report['submissions'], old['rows'], strict=True):
        assert (row['case'], row['arm'], row['original_bound'], row['original_pass'],
                row['by_fixture']) == (raw['case'], raw['arm'], raw['bound'], raw['passed'],
                                        raw['by_fixture'])
        if row['original_bound']:
            assert row['simulations'] == 0 and row['diagnostic'] == row['by_fixture']
        else:
            used += row['simulations']
            assert row['simulations'] == 2
            pre = json.loads((root / 'v1.6/trial' / f"preflight-{row['case']}.json").read_bytes())
            assert verified(dict(eligible=True, bound=True, **row['replay']), pre) == row['diagnostic']
    assert used == report['new_simulations'] == 2
