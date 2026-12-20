"""Local synthetic unit tests. These are not the isolated mechanism runs."""
from pathlib import Path

import pytest

from runtime.phase16 import read
from tools.v12.transfer.packets import seal
from tools.v13.panel import DESIGNS, circuit
from tools.v14.perturb import FAILURE, REGISTRY, add_outputs
from tools.v14.perturb_mechanism import _aliases, _static, prepare
from tools.v14.perturb_probe import probe


@pytest.mark.parametrize('anon', [False, True])
@pytest.mark.parametrize('width', [0, 8, 32])
def test_only_observation_fanout_changes(anon, width):
    for family in DESIGNS:
        for site in range(4):
            rtl, fixed, _, line, _, seed = circuit(family, site, anon)
            updated, corrected = [add_outputs(s, width, anonymous=anon) for s in (rtl, fixed)]
            a, b = updated.splitlines(), corrected.splitlines()
            before = rtl.splitlines()
            assert len(a) == len(before) + width
            assert a[1:len(before)-2] == before[1:-2]
            assert [i for i, (x, y) in enumerate(zip(a, b, strict=True), 1) if x != y] == [line]
            if width == 0:
                assert updated == rtl and corrected == fixed
            else:
                names = a[0].split('output wire ')[1][:-2].split(',')
                assert len(set(names)) == width and a[-2].startswith('assign ' + seed + ' = ^{')
                assert a[-2][:-2].endswith(',' + ','.join(names))
                for name, assignment in zip(names, a[-width-2:-2], strict=True):
                    assert assignment.startswith(f'assign {name} = ')
                    assert name.startswith('q' if anon else 'extra_probe')


def test_no_extra_counts_or_unrelated_sv():
    rtl = circuit(next(iter(DESIGNS)), 0, False)[0]
    with pytest.raises(ValueError, match='unregistered'):
        add_outputs(rtl, 64, anonymous=False)
    with pytest.raises(ValueError, match='unexpected panel header'):
        add_outputs('module x; endmodule', 8, anonymous=False)
    with pytest.raises(ValueError, match='unexpected telemetry'):
        add_outputs(rtl.replace('^{', '{'), 32, anonymous=False)
    with pytest.raises(ValueError, match='collision'):
        add_outputs(rtl.replace('observe0', 'extra_probe0'), 8, anonymous=False)


@pytest.mark.parametrize('variant', ['plain', 'renamed'])
@pytest.mark.parametrize('kind', ['base', 'hierarchy', 'equivalent', 'checker_rewrite', 'no_checker',
                                  'ambiguous_instance', 'no_wave', 'dynamic_address'])
def test_static_interfaces(tmp_path, variant, kind):
    rtl, fixed, tb, target = _static(kind, variant)
    assert 'always @(posedge' in rtl
    assert [i for i, (x, y) in enumerate(zip(rtl.splitlines(), fixed.splitlines(), strict=True), 1)
            if x != y] == [target]
    rename = _aliases(variant)
    seal(tmp_path, rtl, rename('engine'), rename('telemetry'), FAILURE,
         checker=None if kind == 'no_checker' else tb)
    auto = probe(tmp_path)
    if kind in {'ambiguous_instance', 'no_checker', 'checker_rewrite'}:
        # The equivalent for-loop rewrite exposes a known coverage loss.
        assert auto == {'status': 'UNBOUND'}
    else:
        assert auto['status'] == 'STATIC_HYPOTHESIS'
        assert ('unit.sv', target, target) in auto['spans']
    assert probe(tmp_path, {}) == {'status': 'UNBOUND'}
    wrong_direction = dict(request=rename('engine.pending'), wait=rename('engine.start'))
    assert probe(tmp_path, wrong_direction) == {'status': 'UNBOUND'}
    if kind != 'ambiguous_instance':
        manual = probe(tmp_path, dict(wait=rename('engine.pending'), request=rename('engine.start')))
        assert ('unit.sv', target, target) in manual['spans']
        if kind == 'dynamic_address':
            assert ('unit.sv', target, target) in manual['possible']


def test_preserve_previous_runs(tmp_path):
    from tools.v14.perturb import generate
    for create in (generate, prepare):
        with pytest.raises(FileExistsError):
            create(tmp_path)


def test_registration_includes_naming_and_boundary_denominators():
    spec = read(REGISTRY)
    assert spec['role'] == 'seen_diagnostic_only'
    assert spec['panel']['additional_outputs'] == [0, 8, 32]
    assert spec['panel']['variants'] == spec['mechanism']['variants'] == ['plain', 'renamed']
    assert len(set(spec['mechanism']['transforms'] + spec['mechanism']['boundary'])) == 12
    assert spec['mechanism']['binding'] == ['automatic', 'explicit']


@pytest.mark.parametrize('mode,expected', [
    ('normal', 'NO_OBSERVED_STABILITY_VIOLATION'),
    ('flush', 'NO_OBSERVED_STABILITY_VIOLATION'),
    ('unstable', 'VIOLATION'),
    ('unknown', 'UNKNOWN'),
    ('cdc', 'UNKNOWN_CDC'),
])
def test_vcd_handshake_boundary(tmp_path: Path, mode, expected):
    clocks = {'d': {'signal': 'tb.clk'}}
    if mode == 'cdc':
        clocks['aux'] = {'signal': 'tb.aux'}
    contract = dict(domain='d', reset='tb.rst', reset_active='1',
                    valid='tb.v', ready='tb.r', payload=['tb.data'])
    header = """$timescale 1ns $end
$scope module tb $end
$var wire 1 a clk $end
$var wire 1 b rst $end
$var wire 1 c v $end
$var wire 1 d r $end
$var wire 1 e data $end
$var wire 1 f aux $end
$upscope $end
$enddefinitions $end
#0
0a
1b
0c
0d
0e
0f
#5
1a
#7
1f
#10
0a
0b
1c
#15
1a
#20
0a
"""
    middle = {'flush': '1b\n0c', 'unstable': '1e', 'unknown': 'xd'}.get(mode, '0d')
    suffix = '\n#25\n1a\n#30\n0a\n0b\n1c\n1d\n' + ('1e\n' if mode == 'flush' else '')
    (tmp_path/'trace.vcd').write_text(header + middle + suffix + '#35\n1a\n#40\n0a\n')
    assert probe(tmp_path) == {'status': 'UNBOUND'}
    result = probe(tmp_path, dict(clocks=clocks, handshake=contract))
    assert result['status'] == expected
    if mode == 'flush':
        assert 'RESET_RECOVERY_TRANSFER' in result['events']


@pytest.mark.parametrize('variant', ['plain', 'renamed'])
def test_verifier_rejects_non_observation_edits(variant):
    from tools.v14.perturb_verify import _compare_rtl
    anonymous = variant == 'renamed'
    rtl = circuit(next(iter(DESIGNS)), 0, anonymous)[0]
    augmented = add_outputs(rtl, 8, anonymous=anonymous)
    _compare_rtl(rtl, augmented, 8)
    with pytest.raises(ValueError, match='base RTL modified'):
        _compare_rtl(rtl, augmented.replace('posedge', 'negedge'), 8)
    lines = augmented.splitlines()
    lines[-3] = lines[-3].replace(' ^ ', ' | ')
    with pytest.raises(ValueError, match='new output'):
        _compare_rtl(rtl, '\n'.join(lines) + '\n', 8)


def test_mechanism_isolation_excludes_generators_and_evaluators():
    import ast
    from tools.v14.perturb_mechanism import _bridge, _probe_code
    mounts = _probe_code()
    assert all(p.parts[0] == 'runtime' or p.name in
               {'drivers.py', 'monitor.py', 'portfolio.py', 'perturb_probe.py'} for p in mounts)
    assert all(not p.name.startswith(('phase', 'campaign_evaluator')) for p in mounts)
    helpers = [node.name for node in ast.parse(_bridge()).body if isinstance(node, ast.FunctionDef)]
    assert helpers == ['keyword_ranking', 'waveform_baseline']
