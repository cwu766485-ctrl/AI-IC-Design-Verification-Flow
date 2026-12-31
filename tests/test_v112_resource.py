import json
import re

import pytest

from tools.v110.replica.observer import record
from tools.v112.resource import proposals
from tools.v161.check import check_answer

RTL = """module main(input ck, clear, take, grant, input [3:0] value,
                   output reg [3:0] credit, payload);
always @(posedge ck) begin
    if (clear) begin
        credit <= 15;
        payload <= 0;
    end else begin
        if (credit != 0 && take) credit <= credit - 1'b1;
        if (credit != 0 && grant) payload <= value;
    end
end
endmodule
"""


def build(root, mode, seed=0, anonymous=False):
    rtl = RTL
    count = payload = 0
    bench = []
    expected = []
    if mode == 'cancel':
        rtl = rtl.replace('credit != 0 && take', 'take').replace(
            'credit != 0 && grant) payload <= value', 'grant) credit <= credit + 1')
    if mode == 'enable':
        rtl = rtl.replace('credit != 0 && grant','grant').replace('credit != 0 && take','take')
    for i in range(48):
        reset = int(i in (0, 19+seed))
        x, y, value = i % 2, ((i+seed)//2)%2, (3*i+seed) % 16
        if reset:
            count, payload = 15, 0
        elif mode == 'cancel':
            count = (count - x + y) % 16
        elif mode == 'enable':
            count = (count-x) % 16
            if x and not y:
                payload = value
        elif count and x and y:
            count -= 1
            payload = value
        expected.append((payload << 4) | count)
        bench.append(f'clear={reset};take={x};grant={y};value={value};#1;ck=1;#1;ck=0;#1;'
                     f'$display("OBS %0d %b",{i},word);')
    tb = """module tb;
reg ck=0, clear,take,grant;
reg [3:0] value;
wire [3:0] credit,payload;
wire [7:0] word={payload,credit};
main dut(ck,clear,take,grant,value,credit,payload);
initial begin
""" + '\n'.join(bench) + '\nend\nendmodule\n'
    names = ['main','ck','clear','take','grant','credit','payload','value']
    mapping = {n:f'x{20-i}' if anonymous else n for i,n in enumerate(names)}
    def rename(text):
        return re.sub(r'\b\w+\b', lambda m: mapping.get(m[0],m[0]), text)
    root.mkdir()
    (root/'unit.sv').write_text(rename(rtl))
    (root/'bench.sv').write_text(rename(tb))
    case = dict(top=mapping['main'], observe=mapping['credit'], files=['unit.sv'],
                outputs=[mapping['credit'],mapping['payload']], expected=expected)
    (root/'case.json').write_text(json.dumps(case))
    return case


@pytest.mark.parametrize('mode', ['transaction','cancel','enable'])
@pytest.mark.parametrize('anonymous', [True,False])
def test_resource_events(tmp_path, mode, anonymous):
    public = tmp_path/'input'
    case = build(public,mode,anonymous=anonymous)
    build(tmp_path/'unseen',mode,1,anonymous)
    trace = record(public)
    rows = proposals(public,case,trace)
    assert proposals(public,case,dict(trace,probes=[])) == []
    assert proposals(public,case,dict(trace,values=case['expected'])) == []
    row, = [r for r in rows if r['kind'] == 'resource-'+mode]
    assert len(row['edits']) == (1 if mode == 'enable' else 2)
    assert check_answer(public,dict(edits=row['edits'],root_cause='incorrect enable'),
                        tmp_path/'unseen')['status'] == 'VERIFIED'


@pytest.mark.parametrize('expr', ["(credit ^ 4'd1) + 1", "1 + (credit ^ 4'd1)"])
def test_complex_source_not_counted_as_unit_step(tmp_path, expr):
    from types import SimpleNamespace
    from pyslang import ast
    from tools.v14r5.brief import bind
    from tools.v110.state import occurrences, ref
    from tools.v112.resource import _direction

    public = tmp_path / 'input'
    case = build(public, 'transaction')
    rtl = public / 'unit.sv'
    rtl.write_text(rtl.read_text().replace("credit - 1'b1", expr))
    driver, comp, dut = bind(public, case)
    writes = list(occurrences(dut.body, ast.AssignmentExpression))
    assert writes
    assert all(_direction(SimpleNamespace(expr=w.right, target=ref(w.left))) == 0 for w in writes)
