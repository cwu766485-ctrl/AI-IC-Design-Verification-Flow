"""Cross-project checks for the portable interface and conservative structural hint."""
from pathlib import Path

import pytest

from tools.v13.triage import inspect
from tools.v13.independent import compare
from tools.v13.write_cases import circuit
from tools.v12.transfer.packets import seal
from runtime.hardware_debug import HardwareDebug


def cone(root, ops, *, signal='q', observe='mod.y', limit=20, reverse=False):
    header = f'module mod(input wire [7:0] a,b, output wire y); wire [7:0] {signal};'
    statements = [f'assign {signal}[{i}] = a[{i}] {op} b[{i}];' for i, op in enumerate(ops)]
    if reverse:
        statements.reverse()
    src = '\n'.join([header, *statements, f'assign y = &{signal};', 'endmodule'])
    (root/'x.sv').write_text(src)
    cfg = dict(top='mod', rtl_files=['x.sv'], argv=['vcs', 'x.sv'])
    return inspect(root, cfg, [observe], limit)


@pytest.mark.parametrize('ops', ['&&&&', '&|&', '&&||', '&&|^'])
def test_no_unique_consensus(tmp_path, ops):
    assert not any(r['uniform_peers'] for r in cone(tmp_path, ops)['candidates'])


@pytest.mark.parametrize('i', range(6))
def test_operator_moves_with_source_not_name(tmp_path, i):
    ops = '&'*i + '^' + '&'*(5-i)
    for reverse, name in [(False,'ready'),(True,'n999')]:
        result = cone(tmp_path, ops, signal=name, reverse=reverse)
        row = result['candidates'][0]
        assert row['start'] == (7-i if reverse else i+2)
        assert row['uniform_peers'] == 5
        # A deliberate special lane produces the same hint as an accidental one.
        assert result['status'] == 'STATIC_HYPOTHESIS'


def test_ambiguous_or_oversize(tmp_path):
    with pytest.raises(ValueError, match='unresolved'):
        cone(tmp_path, '&&&&', observe='y')
    with pytest.raises(ValueError, match='roots'):
        cone(tmp_path, '&&&&', limit=201)
    report = cone(tmp_path, '&&&&', limit=2)
    assert report['omitted'] == 4 and len(report['candidates']) == 1


def test_user_selected_internal_cone_multifile(tmp_path):
    (tmp_path/'slice.sv').write_text('module c(input wire s,output wire d);\nassign d = !s;\nendmodule')
    (tmp_path/'top.sv').write_text('module t(input wire x,output wire y); c u(x,y); endmodule')
    cfg = dict(top='t', rtl_files=['slice.sv','top.sv'], argv=['vcs','slice.sv','top.sv'])
    for signal in ('t.y','t.u.d'):
        row = inspect(tmp_path,cfg,[signal])['candidates'][0]
        assert (row['file'], row['start']) == ('slice.sv',2)


def test_no_monitor_keeps_all_arms(tmp_path):
    rtl, _, _, _, top, seed = circuit('guard', True)
    config = seal(tmp_path,rtl,top,seed,'UVM_ERROR @ 7 ns: env [UNKNOWN] late')
    result = compare(HardwareDebug(tmp_path,config),contrast=True)
    assert result['fallback']
    assert set(result['arms']) == {'base','matched','full','contrast'}
    assert all(r==result['arms']['base'] for r in result['arms'].values())
