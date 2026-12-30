import json
from pathlib import Path

import pytest

from tools.v14r5.brief import bind, cone, instrument, render
from tools.v14r5.packet import apply_answer, identity, packet


@pytest.fixture
def project(tmp_path):
    folder = tmp_path/'public'
    folder.mkdir()
    (folder/'leaf.v').write_text('''module leaf #(parameter W=1)(input [W-1:0] a,output y);
wire t = ^a;
assign y = t;
endmodule
''')
    (folder/'root.sv').write_text('''module core #(parameter W=2)(input [W-1:0] x,output z);
leaf #(.W(W)) sub(x,z);
endmodule
''')
    (folder/'bench.sv').write_text('''module tb;
reg [3:0] word;
wire bit_out;
integer n;
core #(.W(4)) test_core(word,bit_out);
initial begin
  for(n=0;n<2;n=n+1) begin
    word=n;
    #1 $display("OBS %0d %b",n,bit_out);
  end
end
endmodule
''')
    case = dict(files=['leaf.v', 'root.sv'], top='core', observe='z', expected=[0, 0])
    (folder/'case.json').write_text(json.dumps(case))
    return folder, case


def evidence(folder):
    return dict(inputs=packet(folder), width=1, pins=[{'x': 0}, {'x': 1}], values=[0, 1])


def test_real_specialization(project):
    folder, case = project
    driver, compilation, dut = bind(folder, case)
    text, pins = instrument((folder/'bench.sv').read_text(), dut)
    assert pins == [('x', 4)]
    assert 'test_core.x' in text
    spans, work = cone(folder, case)
    assert ('leaf.v', 2, 2) in spans and ('leaf.v', 3, 3) in spans


def test_keep_physical_lines_across_files(project):
    folder, _ = project
    brief, info = render(folder, evidence(folder), 'Spec')
    assert 'File leaf.v' in brief and 'File root.sv' in brief
    assert '3 assign y = t;' in brief and info['mode'] == 'full'


def test_budget_falls_back_to_bound_dependencies(project):
    folder, _ = project
    file = folder/'root.sv'
    file.write_text(file.read_text()+'/*'+'x'*30000+'*/\n')
    text, info = render(folder, evidence(folder), 'Spec')
    assert len(text.encode()) <= 24000 and info['mode'] == 'cone'
    assert '3 assign y = t;' in text and 'x'*500 not in text


def test_source_change_rejected(project):
    folder, _ = project
    trace = evidence(folder)
    (folder/'leaf.v').write_text('// changed')
    with pytest.raises(ValueError, match='drift'):
        render(folder, trace, 'Spec')


@pytest.mark.parametrize('invalid', ['../leaf.v', 'bench.sv', '-g.v', 'leaf.v', '/unit.v'])
def test_manifest_rejects_unsafe_or_duplicate(project, invalid):
    folder, case = project
    case['files'].append(invalid)
    (folder/'case.json').write_text(json.dumps(case))
    with pytest.raises(ValueError):
        packet(folder)


def test_seal_and_patch(project):
    folder, _ = project
    old = identity(folder)
    edit = dict(file='leaf.v', line=2, before='wire t = ^a;', after='wire t = &a;')
    assert apply_answer(folder, dict(root_cause='test', edits=[edit])) != old


@pytest.mark.parametrize('other', ['bench.sv', 'case.json', '../spec.md', 'root.sv'])
def test_bad_edit_never_partially_applies(project, other):
    folder, _ = project
    old = identity(folder)
    edit = dict(file='leaf.v', line=2, before='wire t = ^a;', after='wire t = &a;')
    with pytest.raises(ValueError):
        apply_answer(folder, dict(root_cause='test', edits=[edit, dict(edit, file=other)]))
    assert identity(folder) == old
