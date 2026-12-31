"""Metamorphic and binding checks for the parameter generator on synthetic wrappers."""
import json
import re

import pytest

from tools.v14r5.brief import bind
from tools.v14r5.packet import measure, packet
from tools.v161.repair import apply_answer
from tools.v19.params import LIMIT, proposals


LEAF = """module pipe #(parameter SZ=1, MASK=0)
(input [SZ-1:0] u,output [SZ-1:0] v);
assign v=u ^ MASK;
endmodule
"""
TOP = """module shell #(parameter LANES=5, INIT=7)
(input [LANES-1:0] a,output [LANES-1:0] z);
%s
endmodule
"""


def fixture(p, instance, *, leaf=LEAF, top=TOP, crlf=False):
    case=dict(files=['leaf.sv','wrap.sv'],top='shell',observe='z',expected=[1])
    (p/'case.json').write_text(json.dumps(case))
    (p/'bench.sv').write_text('module tb; shell dut(); endmodule\n')
    for name,text in [('leaf.sv',leaf),('wrap.sv',top % instance)]:
        (p/name).write_bytes(text.replace('\n','\r\n' if crlf else '\n').encode())
    return case


def rebound(p,case,row):
    assert len(row['edits'])==len({e['line'] for e in row['edits']})<=8
    assert all(e['file']=='wrap.sv' and '\n' not in e['after'] for e in row['edits'])
    apply_answer(p,dict(root_cause='synthetic test',edits=row['edits']))
    _,comp,dut=bind(p,case)
    inst=next(i for i in dut.body if i.name=='s')
    return [int(p.value.value) for p in inst.body.parameters]


@pytest.mark.parametrize('args,contains',[
    ('#(.SZ(LANES))', '.MASK(INIT)'),
    ('#(LANES)', '#(LANES, INIT)'),
    ('#(.SZ(LANES),.MASK())', '.MASK(INIT)'),
    ('#(.SZ(LANES),.MASK(0))', '.MASK(INIT)'),
])
def test_forward_symbolically(tmp_path,args,contains):
    case=fixture(tmp_path,f'pipe {args} s(a,z);')
    original=packet(tmp_path)
    rows=proposals(tmp_path,case)
    assert packet(tmp_path)==original and rows==proposals(tmp_path,case)
    assert contains in rows[0]['edits'][0]['after']
    assert rebound(tmp_path,case,rows[0])==[5,7]


@pytest.mark.parametrize('args',['', '#()', '#(.SZ(2))', '#(INIT)', '#(.SZ(INIT))'])
def test_structural_packed_width_precedes_other_parameters(tmp_path,args):
    case=fixture(tmp_path,f'pipe {args} s(a,z);')
    best=proposals(tmp_path,case)[0]
    assert 'LANES' in best['edits'][0]['after']
    assert rebound(tmp_path,case,best)==[5,0]


@pytest.mark.parametrize('args,n',[
    ('#(.SZ(INIT),.MASK(LANES))',1),
    ('#(.SZ(INIT),\n.MASK(LANES))',2),
    ('#(INIT,LANES)',1),
])
def test_swap_atomic_and_crlf(tmp_path,args,n):
    case=fixture(tmp_path,f'pipe {args} s(a,z);',crlf=True)
    best=proposals(tmp_path,case)[0]
    assert best['kind']=='param-swap' and len(best['edits'])==n
    assert rebound(tmp_path,case,best)==[5,7]
    assert b'\n' not in (tmp_path/'wrap.sv').read_bytes().replace(b'\r\n',b'')


def test_no_literal_specialization_for_fixed_vector(tmp_path):
    case=fixture(tmp_path,'pipe s(a,z);',top="""module shell(input [11:0] a,output [11:0] z);
%s
endmodule
""")
    rows=proposals(tmp_path,case)
    assert len(rows)==1 and '$bits(a)' in rows[0]['edits'][0]['after']
    assert rebound(tmp_path,case,rows[0])==[12,0]


def test_bundle_both_width_changes(tmp_path):
    case=fixture(tmp_path,'pipe s(a,z);',top=TOP.replace('output [LANES','output [INIT'),
                 leaf=LEAF.replace('MASK=0','MASK=2').replace('output [SZ','output [MASK'))
    row=proposals(tmp_path,case)[0]
    assert row['kind']=='param-bundle'
    assert rebound(tmp_path,case,row)==[5,7]


def test_shadowed_parent_symbol_does_not_leak_into_generate(tmp_path):
    case=fixture(tmp_path,'''if (LANES>0) begin : stage
 localparam INIT=13;
 pipe #(.SZ(LANES)) s(a,z);
end''')
    assert all('INIT' not in e['after'] for r in proposals(tmp_path,case) for e in r['edits'])


def test_renaming_is_equivariant(tmp_path):
    case=fixture(tmp_path,'pipe #(.SZ(LANES)) s(a,z);')
    old=proposals(tmp_path,case)
    table={'SZ':'i1','MASK':'i2','LANES':'i4','INIT':'i3','pipe':'i0'}
    def rename(s):
        return re.sub(r'\b[A-Za-z_]\w*',lambda m:table.get(m[0],m[0]),s)
    for f in case['files']:
        path=tmp_path/f
        path.write_text(rename(path.read_text()))
    assert old and json.loads(rename(json.dumps(old)))==proposals(tmp_path,case)


@pytest.mark.parametrize('declaration',[
    'pipe s(a,z), t(a,);',
    'pipe #(.SZ(LANES), .MASK(INIT)) s [1:0](a,z);',
    chr(96)+'define ARG LANES\npipe #(.SZ('+chr(96)+'ARG)) s(a,z);',
])
def test_refuse_shared_array_or_macro_headers(tmp_path,declaration):
    case=fixture(tmp_path,declaration)
    assert not proposals(tmp_path,case)


def test_skip_type_parameters_and_no_actual_change(tmp_path):
    case=fixture(tmp_path,'pipe s(a,z);',leaf=LEAF.replace('parameter SZ','parameter type T=bit, parameter SZ'))
    assert proposals(tmp_path,case)==[]


def test_no_extra_hypothesis_when_all_values_match(tmp_path):
    case=fixture(tmp_path,'pipe #(.SZ(LANES),.MASK(INIT)) s(a,z);',top=TOP.replace('INIT=7','INIT=5'))
    assert not proposals(tmp_path,case)


def test_limit_and_dedup(tmp_path):
    cases='\n'.join(f'pipe #(.SZ(LANES)) s{i}(a,);' for i in range(220))
    case=fixture(tmp_path,cases)
    rows=proposals(tmp_path,case)
    assert len({json.dumps(r['edits']) for r in rows})==len(rows)==LIMIT


def test_forward_generalizes_to_two_unseen_parameterizations(tmp_path):
    case=fixture(tmp_path,'pipe #(.SZ(LANES)) s(a,z);')
    original=(tmp_path/'wrap.sv').read_bytes()
    proposal=proposals(tmp_path,case)[0]
    for n,m in [(5,7),(7,53),(13,1357)]:
        (tmp_path/'wrap.sv').write_bytes(original)
        (tmp_path/'bench.sv').write_text(f"""module tb;
wire [{n-1}:0] out;
shell #({n},{m}) dut({n}'d1,out);
initial begin #1; $display("OBS 0 %b",out); end
endmodule
""")
        assert measure(tmp_path)==([1],n)
        assert rebound(tmp_path,case,proposal)==[n,m]
        assert measure(tmp_path)==([m^1],n)


def test_local_generate_argument_is_not_a_parent_forward(tmp_path):
    case=fixture(tmp_path,'''if (LANES>0) begin : stage
 localparam INIT=13;
 pipe #(.SZ(LANES),.MASK(INIT+1)) s(a,z);
end''')
    rows=proposals(tmp_path,case)
    assert rows and all('INIT' not in e['after'] for r in rows for e in r['edits'])


def test_distinct_value_bindings_can_swap_without_width_error(tmp_path):
    leaf="""module pipe #(parameter A=1,B=2)(input [4:0] u,output [4:0] v);
assign v=(u-A)+B;
endmodule
"""
    case=fixture(tmp_path,'pipe #(.A(INIT),.B(LANES)) s(a,z);',leaf=leaf)
    best=proposals(tmp_path,case)[0]
    assert best['kind']=='param-swap'
    assert rebound(tmp_path,case,best)==[5,7]


def test_current_configuration_expected_outputs_not_used(tmp_path):
    case=fixture(tmp_path,'pipe #(.SZ(LANES)) s(a,z);')
    first=proposals(tmp_path,case)
    case['expected']=[4,21,9]
    (tmp_path/'case.json').write_text(json.dumps(case))
    assert proposals(tmp_path,case)==first


def test_no_numeric_override_for_out_of_scope_parameter(tmp_path):
    case=fixture(tmp_path,'pipe #(.SZ(LANES)) s(a,z);\nlocalparam MORE=2;')
    rows=proposals(tmp_path,case)
    assert rows and not any('MORE' in e['after'] for r in rows for e in r['edits'])
