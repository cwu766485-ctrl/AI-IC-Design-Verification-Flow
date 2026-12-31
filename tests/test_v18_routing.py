"""Tiny self-contained public routing examples. No project or model access."""
import json
import re

import pytest

from tools.v14r5.brief import bind
from tools.v161.repair import apply_answer
from tools.v18.routing import proposals


def design(tmp_path, rtl, child=None, *, file='top.sv', crlf=False):
    files = [file]
    if child:
        files.insert(0, 'stage.sv')
        (tmp_path/'stage.sv').write_text(child)
    (tmp_path/file).write_bytes(rtl.replace('\n','\r\n' if crlf else '\n').encode())
    case = dict(files=files, top='dut', expected=[1], observe='y')
    (tmp_path/'case.json').write_text(json.dumps(case))
    (tmp_path/'bench.sv').write_text('module tb; dut under_test(); endmodule\n')
    return case


STAGE = '''module stage(input [3:0] a,b, output [3:0] z);
assign z = a;
endmodule
'''


def values(rows, kind):
    return [r['edit']['after'] for r in rows if r['kind']=='route-'+kind]


def test_named_and_positional_ports_and_sibling_output(tmp_path):
    case = design(tmp_path, '''module dut(input [3:0] f,g, output [3:0] y);
wire [3:0] pipe;
stage u(.a(f), .b(g), .z(pipe));
stage v(f, g, y);
endmodule
''', STAGE)
    rows = proposals(tmp_path,case)
    assert 'stage u(.a(g), .b(f), .z(pipe));' in values(rows,'port-swap')
    assert 'stage v(g, f, y);' in values(rows,'port-swap')
    assert 'stage v(pipe, g, y);' in values(rows,'port')
    assert all('.a(pipe)' not in x and '.b(pipe)' not in x for x in values(rows,'port'))
    assert 'assign z = b;' in values(rows, 'source')
    assert len({(r['edit']['file'],r['edit']['line'],r['edit']['after']) for r in rows}) == len(rows)
    for row in rows:
        path = tmp_path / row['edit']['file']
        original = path.read_bytes()
        apply_answer(tmp_path, dict(root_cause='synthetic', edits=[row['edit']]))
        bind(tmp_path,case)
        path.write_bytes(original)


def test_type_sign_state_driver_and_scope(tmp_path):
    case = design(tmp_path, '''module dut(input [3:0] f,g, input signed [3:0] neg,
input bit [3:0] two, input [2:0] short_bus,output [3:0] y);
wire [3:0] undriven;
stage u(.a(f), .b(f), .z(y));
wire [3:0] future = g;
endmodule
''', STAGE)
    ports = values(proposals(tmp_path,case),'port')
    assert set(ports) == {'stage u(.a(g), .b(f), .z(y));','stage u(.a(f), .b(g), .z(y));'}


def test_constants_dynamic_indexes_and_implicit_ports(tmp_path):
    case = design(tmp_path, '''module dut(input [3:0] a,b, input [7:0] bus, input [1:0] k,
output [3:0] y);
stage u(.a,.b(bus[k+:4]),.z(y));
stage v(.a(4'b1000),.b,.z());
endmodule
''', STAGE)
    assert not [r for r in proposals(tmp_path,case) if r['edit']['file'] == 'top.sv']


@pytest.mark.parametrize(('bounds','before','other'), [
    ('7:0','7 -: 4','3:0'), ('0:7','0 +: 4','4:7'),
    ('9:2','5:2','9:6'), ('2:9','2:5','6:9'), ('5:-2','5:2','1:-2')])
def test_static_lane_bounds(tmp_path,bounds,before,other):
    case = design(tmp_path, f'''module dut(input [{bounds}] f,g, output [3:0] y);
assign y = f[{before}];
endmodule
''')
    rows = proposals(tmp_path,case)
    assert f'assign y = f[{other}];' in values(rows,'lane')
    assert f'assign y = g[{before}];' in values(rows,'source')
    for entry in values(rows,'lane'):
        a,b = map(int, re.search(r'\[(-?\d+):(-?\d+)\]',entry).groups())
        l,r = map(int,bounds.split(':'))
        assert (a>b)==(l>r) and abs(a-b)==3 and min(l,r) <= min(a,b) <= max(a,b) <= max(l,r)


def test_bit_select_concat_and_byte_anchors(tmp_path):
    case = design(tmp_path, '''module dut(input [3:0] f,g, output [3:0] y);
  /* 字 */ assign y = {f[0], g[2], f[3:2]}; // preserve
endmodule
''',crlf=True)
    rows = proposals(tmp_path,case)
    assert '/* 字 */ assign y = {g[2], f[0], f[3:2]}; // preserve' in values(rows,'concat-swap')
    assert '/* 字 */ assign y = {f[1], g[2], f[3:2]}; // preserve' in values(rows,'lane')
    assert '/* 字 */ assign y = {g[0], g[2], f[3:2]}; // preserve' in values(rows,'concat-source')
    assert all(r['edit']['line']==2 for r in rows)
    apply_answer(tmp_path,dict(root_cause='synthetic',edits=[rows[0]['edit']]))
    assert (tmp_path/'top.sv').read_bytes().count(b'\r\n') == 3
    bind(tmp_path,case)


def test_conditional_data_only_and_clock_exclusion(tmp_path):
    case = design(tmp_path, '''module dut(input clock,flag,u,v,output logic y);
always_ff @(posedge clock)
  y <= flag ? u : v;
endmodule
''')
    rows = proposals(tmp_path,case)
    assert 'y <= flag ? v : v;' in values(rows,'source')
    assert all('clock' not in v and v.startswith('y <= flag ?') for v in values(rows,'source'))


def test_macro_body_never_edited(tmp_path):
    case = design(tmp_path, '''`define INPUT f
module dut(input [3:0] f,g, output [3:0] y);
assign y = `INPUT;
endmodule
''')
    assert proposals(tmp_path,case) == []


def test_anonymizing_and_renaming_files_preserves_order(tmp_path):
    def run(alias, filename):
        path = tmp_path / filename
        path.mkdir()
        src = '''module dut(input [3:0] data_a,data_b,output [3:0] y);
stage next_one(data_a,data_b,y);
endmodule
'''
        for a,b in alias.items():
            src = src.replace(a,b)
        case = design(path,src,STAGE,file=filename)
        result = []
        for row in proposals(path,case):
            text = row['edit']['after']
            for a,b in alias.items():
                text = text.replace(b,a)
            result.append((row['kind'],text))
        return result
    original = run({}, 'first.sv')
    assert original and original == run({'data_a':'z90','data_b':'a77','next_one':'i56'}, 'zz.sv')


def test_mixed_specializations_and_unused_generate(tmp_path):
    case = design(tmp_path, '''module dut(input [7:0] p,q,output [7:0] y);
core #(.W(8)) u(p,q,y);
core #(.W(4)) v(p[3:0],q[3:0],);
if(0) begin : unused
core #(.W(8)) w(p,q,);
end
endmodule
''', '''module core #(parameter W=4)(input [W-1:0] a,b,output [W-1:0] z);
assign z = a;
endmodule
''')
    rows = proposals(tmp_path,case)
    assert rows and all(r['edit']['file']=='top.sv' and r['edit']['line'] in (2,3) for r in rows)


def test_large_pool_cap_and_determinism(tmp_path):
    ports = ','.join(f'f{i}' for i in range(42))
    wires = ''.join(f'wire [3:0] x{i} = f0;\n' for i in range(60))
    case = design(tmp_path, f'module dut(input [3:0] {ports}, output [3:0] y);\n'+wires+'assign y = f1;\nendmodule\n')
    rows = proposals(tmp_path,case)
    assert len(rows) == 500 and rows == proposals(tmp_path,case)
    assert len({r['edit']['line'] for r in rows}) == 61


def test_edge_inputs_are_not_data_donors_across_modules(tmp_path):
    case = design(tmp_path, '''module dut(input tick,u,v,output y);
stage q(tick,u,y);
endmodule
''', '''module stage(input c,d,output logic z);
always_ff @(posedge c) z <= d;
endmodule
''')
    rows = proposals(tmp_path,case)
    assert values(rows,'port') == ['stage q(tick,v,y);']
    assert not values(rows,'port-swap')


def test_comb_sensitivity_and_different_declared_ranges(tmp_path):
    case = design(tmp_path, '''module dut(input [5:2] u,v, input [0:3] q, output logic y);
always @(u or v or q)
    y = u[2];
endmodule
''')
    rows = proposals(tmp_path,case)
    assert 'y = v[2];' in values(rows,'source')
    assert 'y = q[2];' not in values(rows,'source')
    assert not any(r['edit']['line']==2 for r in rows)
