"""R3 public-packet and diagnostic invariants. Only the standalone demo is simulated."""
import json
import shutil

import pytest

from tools.v14r3 import agent, edits, engine


EXAMPLE = agent.ROOT / 'examples/v14r3'
LIMITS = agent.read(agent.POLICY)['limits']
icarus = pytest.mark.skipif(not all(shutil.which(n) for n in ('iverilog', 'vvp')),
                            reason='offline Icarus fixture requires iverilog and vvp')


@pytest.fixture
def packet(tmp_path):
    return shutil.copytree(EXAMPLE/'packet', tmp_path/'case')


def test_observation_width_and_integer_encoding():
    assert engine.parse('OBS 0 0000\nOBS 1 0010\nOBS 2 1111\n', 3) == ([0, 2, 15], 4)


@pytest.mark.parametrize('text', [
    '', 'OBS 1 0', 'OBS 0 0\nOBS 0 1', 'OBS 0 00\nOBS 1 1',
    'OBS 0 1x\nOBS 1 10', 'OBS 0 z\nOBS 1 1', 'OBS 0 1\nOBS 1 0\nOBS 2 1',
    'OBS 0 1\nOBS 1 0\nwarning', 'OBS 0 1\nOBS 1 1 meta', 'OBS 0 1',
    'OBS 0 '+'0'*4097+'\nOBS 1 1'
])
def test_untrusted_observations_rejected(text):
    with pytest.raises(ValueError):
        engine.parse(text, 2)


@pytest.mark.parametrize('extra', [
    {'target': 3}, {'hidden_expected': [1]}, {'top': 'parent.child'}, {'observe': 'q[0]'},
    {'expected': [False]}, {'expected': []}, {'expected': [1 << 4096]}, {'expected': [-1]},
    {'expected': [0] * (LIMITS['checkpoints'] + 1)},
])
def test_case_has_no_side_channel(extra):
    case = dict(top='u', observe='q', expected=[0, 1])
    case.update(extra)
    with pytest.raises(ValueError):
        engine.check_case(case, LIMITS)


def test_changed_does_not_imply_recovered():
    # Wrong-to-wrong, wrong-to-correct, unchanged wrong, regression, unchanged pass.
    assert engine.effects([1]*5, [2, 0, 2, 1, 1], [0, 1, 2, 0, 1]) == dict(
        changed=2, recovered=1, regressed=1)
    with pytest.raises(ValueError, match='count drift'):
        engine.effects([1], [0], [])


def _probe(span, change, good, loss):
    return dict(edit=dict(span=span), changed=change, recovered=good, regressed=loss)


def test_counterfactual_ranking_and_static_control():
    a, b, c = [('unit.sv', i, i) for i in (1, 2, 3)]
    pool = {a:dict(priority=1), b:dict(priority=2), c:dict(priority=2)}
    probes = [_probe(a, 2, 1, 2), _probe(b, 1, 1, 0), _probe(c, 3, 0, 0),
              dict(error='COMPILE'), _probe(b, 0, 0, 1)]
    static = [dict(spans=[a], tail=1), dict(spans=[b, c], tail=3)]
    assert engine.ranking(pool, probes, 'S', 3, 3) == static
    assert engine.ranking(pool, probes, 'R', 3, 0) == static
    assert engine.ranking(pool, probes, 'X', 3, 3)[0]['spans'] == [c]
    assert engine.ranking(pool, probes, 'R', 3, 3)[0]['spans'] == [b]
    assert engine.ranking(pool, probes[::-1], 'R', 3, 3) == engine.ranking(pool, probes, 'R', 3, 3)


def test_admission_accounts_for_union_and_skips_entire_tie():
    a, b, c = [('unit.sv', x, y) for x, y in ((1, 2), (2, 3), (4, 4))]
    raw = {a:dict(priority=1), b:dict(priority=1), c:dict(priority=2)}
    assert set(engine.admit(raw, dict(candidates=2, lines=3))) == {a, b}
    assert set(engine.admit(raw, dict(candidates=2, lines=2))) == {c}
    assert set(engine.admit(raw, dict(candidates=1, lines=4))) == {c}


def test_utf8_byte_ranges_keep_headers_lhs_and_unselected_lines():
    rtl = """// 端口
module x(input [3:0] a,b,output reg [3:0] q);
always @* begin
 if (!a[1]) q[3:2] = b[1:0] + 2'd1;
 else q[3:2] = a[2:1] ^ b[2:1];
end
endmodule
"""
    wide, precise = ('unit.sv', 4, 5), ('unit.sv', 4, 4)
    seq = edits.variants(rtl, [wide, precise], 128)
    assert edits.variants(rtl, [wide, precise], 2) == seq[:2]
    assert [v['span'] for v in seq[:2]] == [wide, precise]
    assert {v['kind'] for v in seq} >= {'guard', 'operator', 'literal', 'remove_inversion'}
    assert len({(v['start'], v['end'], v['after']) for v in seq}) == len(seq)
    for v in seq:
        assert v['span'] == (precise if v['line']==4 else wide)
        assert rtl.encode()[v['start']:v['end']].decode() == v['before']
        candidate = edits.apply(rtl, v)
        assert candidate.count('q[3:2] =') == 2
        assert [i for i,(s,t) in enumerate(zip(rtl.splitlines(), candidate.splitlines(), strict=True),1)
                if s!=t] == [v['line']]
    assert edits.variants(rtl, [('unit.sv', 2, 2)], 10) == []


@pytest.mark.parametrize('change', [{'start': -1}, {'end': 5}, {'end': 1}, {'before': '-'}])
def test_apply_rejects_stale_or_invalid_range(change):
    edit = dict(start=1, end=2, before='+', after='-')
    edit.update(change)
    with pytest.raises(ValueError, match='edit mismatch'):
        edits.apply('a+b', edit)


@pytest.mark.parametrize('name', ['truth.json', 'candidate.sv', 'hidden.sv', 'case.json.bak'])
def test_undeclared_files_never_mounted(packet, name):
    (packet/name).touch()
    with pytest.raises(ValueError, match='unexpected'):
        agent.packet(packet, 'probe')


@pytest.mark.parametrize('kind', ['soft', 'hard', 'oversize'])
def test_no_linked_or_oversized_files(packet, kind):
    path = packet/'unit.sv'
    source = path.rename(packet.parent/'private')
    if kind=='soft':
        path.symlink_to(source)
    elif kind=='hard':
        path.hardlink_to(source)
    else:
        path.write_bytes(b' ' * (2**22+1))
    with pytest.raises(ValueError, match='unsafe'):
        agent.packet(packet, 'observe')


def test_review_requires_candidate_and_no_output_overlap(packet):
    with pytest.raises(ValueError, match='unexpected'):
        agent.packet(packet, 'review')
    with pytest.raises(ValueError, match='inside input'):
        agent.execute(packet, packet/'out', 'observe')
    assert not (packet/'out').exists()


@icarus
def test_observe_reports_only_first_mismatch(packet):
    seal = agent.packet(packet, 'observe')
    result = engine.observe(packet, 'observe', LIMITS)
    report = result['report']
    assert report['kind']=='PUBLIC_CHECKS_ONLY' and report['status']=='REPRODUCED'
    assert (report['attempts'], report['failed'], report['passed'])==(1, 2, 6)
    assert report['first_mismatch']==dict(checkpoint=5, observed=1, expected=0)
    assert report['source_sha256']==seal['unit.sv']
    assert not result['probes'] and not result['ranks']
    assert agent.packet(packet, 'observe')==seal


@icarus
@pytest.mark.parametrize('source, status, recovered, regressed', [
    ('patches/correct.sv', 'PUBLIC_PASS', 2, 0),
    ('patches/regression.sv', 'REGRESSION', 2, 2),
    ('packet/unit.sv', 'INCOMPLETE', 0, 0),
])
def test_review_distinguishes_recovery_from_regression(packet, source, status, recovered, regressed):
    shutil.copyfile(EXAMPLE/source, packet/'candidate.sv')
    seal = agent.packet(packet, 'review')
    report = engine.observe(packet, 'review', LIMITS)['report']
    assert (report['status'],report['recovered'],report['regressed'])==(status,recovered,regressed)
    assert report['attempts']==2 and report['candidate_sha256']==seal['candidate.sv']
    assert ('first_regression' in report)==bool(regressed)
    assert ('first_remaining' in report)==(status=='INCOMPLETE')
    assert agent.packet(packet, 'review')==seal


@icarus
def test_review_compile_error_is_not_recovery(packet):
    (packet/'candidate.sv').write_text('this is invalid')
    report = engine.observe(packet, 'review', LIMITS)['report']
    assert report['status']=='INVALID_CANDIDATE' and report['reason']=='COMPILE'
    assert 'recovered' not in report


@icarus
def test_probe_records_precise_hypothesis_and_never_applies_it(packet):
    seal = agent.packet(packet, 'probe')
    result = engine.observe(packet, 'probe', LIMITS)
    report = result['report']
    assert report['status']=='HYPOTHESIS' and report['plausible']==1
    assert report['attempts']==1+len(result['probes']) <= 1+LIMITS['edits']
    assert len(agent.encoded(report))<=LIMITS['bytes']
    assert set(result['ranks'])=={'S','R1','X1','R8','X8','R32','X32'}
    evidence = report['evidence']
    original = (packet/'unit.sv').read_text()
    candidate = edits.apply(original,evidence['edit'])
    assert candidate==(EXAMPLE/'patches/correct.sv').read_text()
    assert engine.digest(candidate.encode())==evidence['trial_sha256']
    assert evidence['source']['excerpt']==original.splitlines()[2]
    assert agent.packet(packet, 'probe')==seal


@icarus
@pytest.mark.parametrize('override, reason', [
    (dict(bytes=1), 'BYTE_LIMIT'), (dict(candidates=1), 'TRUNCATED')
])
def test_public_match_does_not_override_safety_limits(packet, override, reason):
    report = engine.observe(packet, 'probe', dict(LIMITS, **override))['report']
    assert report['plausible']>=1 and report['status']=='ABSTAIN'
    assert report['reason']==reason and 'evidence' not in report


@icarus
def test_probe_no_failure_is_one_attempt(packet):
    shutil.copyfile(EXAMPLE/'patches/correct.sv', packet/'unit.sv')
    result = engine.observe(packet, 'probe', LIMITS)
    report = result['report']
    assert report['status']=='NO_FAILURE' and report['attempts']==1
    assert 'first_mismatch' not in report and not result['probes']


def test_invalid_case_rejected_before_any_simulation(packet, monkeypatch):
    monkeypatch.setattr(engine, 'simulate', lambda *a:pytest.fail('should not simulate'))
    case = agent.read(packet/'case.json')
    (packet/'case.json').write_text(json.dumps(dict(case, target=3)))
    with pytest.raises(ValueError, match='invalid public keys'):
        engine.observe(packet, 'observe', LIMITS)
