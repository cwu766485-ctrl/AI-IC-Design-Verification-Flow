"""Exercise transaction repairs with real Icarus simulation and independent stimuli."""
import json
import re

import pytest

from tools.v14r5.packet import measure, packet
from tools.v14r6.observe import record
from tools.v161.check import check_answer
from tools.v19.source import identity
from tools.v111.joint import proposals

CAPTURE = """module m(input ck, rst, go, input [3:0] p, q, output reg [3:0] lo, hi);
localparam [1:0] S0=0, S1=1;
reg [1:0] st;
always @(posedge ck) begin
    if (rst) begin
        st <= S0;
        lo <= 0;
        hi <= 0;
    end else begin
        case (st)
            S0: if (go) st <= S1;
            S1: begin
                lo <= p;
                hi <= q;
                st <= S0;
            end
        endcase
    end
end
endmodule
"""

ENABLE = """module m(input ck, rst, go, ack, input [3:0] p,
         output reg [1:0] st, output reg [3:0] lo);
localparam [1:0] S0=0, S1=1;
always @(posedge ck) begin
    if (rst) begin
        st <= S0;
        lo <= 0;
    end else begin
        case (st)
            S0: begin
                if (go) st <= S1;
                if (ack) lo <= p;
            end
            S1: st <= S0;
        endcase
    end
end
endmodule
"""

PIPELINE = """module m(input ck, rst, go, ack, input [3:0] p, q, output reg [3:0] lo, hi);
reg [3:0] r0, r1;
always @(posedge ck) begin
    if (rst) begin
        r0 <= 0;
        r1 <= 0;
        lo <= 0;
        hi <= 0;
    end else begin
        if (go) begin
            r0 <= p;
            r1 <= q;
        end
        if (ack) begin
            lo <= p;
            hi <= q;
        end
    end
end
endmodule
"""

CAPTURE_SPLIT = """module m(input ck, rst, go, input [3:0] p, q, output reg [3:0] lo, hi);
localparam [1:0] S0=0, S1=1;
reg [1:0] st, nx;
always @* begin
    nx = st;
    case (st)
        S0: if (go) nx = S1;
        S1: nx = S0;
        default: nx = S0;
    endcase
end
always @(posedge ck or posedge rst) begin
    if (rst) st <= S0;
    else st <= nx;
end
always @(posedge ck or posedge rst) begin
    if (rst) begin
        lo <= 0;
        hi <= 0;
    end else if (st == S1) begin
        lo <= p;
        hi <= q;
    end
end
endmodule
"""

ALIASES = dict(m='muxrow', ck='clk_d0', rst='i9', go='a5', ack='p16',
               p='d5', q='d6', lo='o1', hi='o2', st='z6', nx='b4',
               S0='LT_A', S1='LT_B', r0='p20', r1='w6')


def fixture(path, mode, *, rtl=None, rename=False, seed=0):
    path.mkdir()
    code = {'capture': CAPTURE, 'enable': ENABLE, 'pipeline': PIPELINE,
            'capture_split': CAPTURE_SPLIT}[mode] if rtl is None else rtl
    pattern = '10011010110100011100101110100110'
    data = []
    expected = []
    stage_a = stage_b = low = high = state = 0
    for i in range(28):
        rst = int(i in {0, 17 + seed})
        go = int(pattern[(i + 5 * seed) % len(pattern)])
        ack = int(pattern[(7 * i + 3 + 3 * seed) % len(pattern)])
        a = (5 * i + 2 + 7 * seed) % 16
        b = (3 * i + 1 + 5 * seed) % 16
        if rst:
            stage_a = stage_b = low = high = state = 0
        elif mode.startswith('capture'):
            if state:
                low, high, state = stage_a, stage_b, 0
            elif go:
                stage_a, stage_b, state = a, b, 1
        elif mode == 'enable':
            if state:
                state = 0
            elif go and ack:
                state, low = 1, a
        elif mode == 'pipeline':
            if ack:
                low, high = stage_a, stage_b
            if go:
                stage_a, stage_b = a, b
        expected.append((state << 4 | low) if mode == 'enable' else (high << 4 | low))
        data.append(f'rst={rst}; go={go}; ack={ack}; p={a}; q={b}; '
                    '#1; ck=1; #1; ck=0; #1; $display("OBS %0d %b",i,word); i=i+1;')
    outputs = ['lo', 'st' if mode == 'enable' else 'hi']
    ports = ','.join('.' + n + '(' + n + ')' for n in
                     (('ck', 'rst', 'go', 'ack', 'p', 'lo', 'st') if mode == 'enable' else
                      ('ck', 'rst', 'go', 'ack', 'p', 'q', 'lo', 'hi') if mode == 'pipeline' else
                      ('ck', 'rst', 'go', 'p', 'q', 'lo', 'hi')))
    bench = f"""module tb;
reg ck=0, rst=0, go, ack;
reg [3:0] p, q;
wire [3:0] lo, hi;
wire [1:0] st;
wire [{5 if mode == 'enable' else 7}:0] word = {{{outputs[1]},lo}};
integer i=0;
m dut({ports});
initial begin
{chr(10).join(data)}
end
endmodule
"""
    name = 'm'
    if rename:
        remap = lambda m: ALIASES.get(m.group(), m.group())
        code, bench = (re.sub(r'\b\w+\b', remap, text) for text in (code, bench))
        name = ALIASES[name]
        outputs = [ALIASES[n] for n in outputs]
    filename = name + '.sv'
    case = dict(top=name, observe=outputs[0], files=[filename], expected=expected, outputs=outputs)
    (path / filename).write_text(code)
    (path / 'bench.sv').write_text(bench)
    (path / 'case.json').write_text(json.dumps(case))
    return path, case


@pytest.mark.parametrize('mode,kind', [
    ('capture', 'joint-accept-capture'),
    ('capture_split', 'joint-accept-capture'),
    ('enable', 'joint-state-transfer-enable'),
    ('pipeline', 'joint-pipeline-stage'),
])
@pytest.mark.parametrize('rename', [False, True])
def test_joint_repairs(tmp_path, mode, kind, rename):
    public, case = fixture(tmp_path / 'public', mode, rename=rename)
    extra, _ = fixture(tmp_path / 'extra', mode, rename=rename, seed=1)
    seal = packet(public)
    trace = record(public)
    assert trace['values'] != case['expected']
    rows = proposals(public, case, trace)
    assert rows == proposals(public, case, trace)
    assert len(rows) <= 160 and len({identity(row['edits']) for row in rows}) == len(rows)
    assert all(1 <= len(row['edits']) <= 8 and row['reasons'] and row['kind'].startswith('joint-')
               for row in rows)
    selected, = [row for row in rows if row['kind'] == kind]
    assert len(selected['edits']) >= 2
    answer = dict(root_cause='The fields must follow the same transaction.', edits=selected['edits'])
    assert check_answer(public, answer, extra)['status'] == 'VERIFIED'
    assert packet(public) == seal


def test_unrelated_state_and_data_are_not_combined(tmp_path):
    rtl = ENABLE.replace('if (ack) lo <= p;\n            end\n            S1: st <= S0;',
                         'end\n            S1: begin\n                if (ack) lo <= p;\n                st <= S0;\n            end')
    public, case = fixture(tmp_path / 'public', 'enable', rtl=rtl)
    assert proposals(public, case, record(public)) == []


def test_reject_separate_clock_domains(tmp_path):
    rtl = PIPELINE.replace(
        '        if (ack) begin\n            lo <= p;\n            hi <= q;\n        end\n',
        ''
    ).replace('        lo <= 0;\n        hi <= 0;\n', '').replace('endmodule', '''
always @(negedge ack) begin
    lo <= p;
    hi <= q;
end
initial begin
    lo = 0;
    hi = 0;
end
endmodule''')
    public, case = fixture(tmp_path / 'public', 'pipeline', rtl=rtl)
    assert proposals(public, case, record(public)) == []


def test_reject_single_field_and_already_passing_design(tmp_path):
    rtl = CAPTURE.replace('hi <= q;', 'hi <= 0;')
    public, case = fixture(tmp_path / 'public', 'capture', rtl=rtl)
    trace = record(public)
    assert proposals(public, case, trace) == []
    assert proposals(public, dict(case, expected=measure(public)[0]), trace) == []


def test_conditional_output_is_not_a_direct_alias(tmp_path):
    rtl = PIPELINE.replace('output reg [3:0] lo, hi', 'output [3:0] lo, hi').replace(
        'reg [3:0] r0, r1;', '''reg [3:0] r0, r1, x, z;
assign lo = go ? x : 0;
assign hi = z ^ p;''').replace('lo <=', 'x <=').replace('hi <=', 'z <=')
    folder, case = fixture(tmp_path/'public', 'pipeline', rtl=rtl)
    assert proposals(folder, case, record(folder)) == []


def test_visible_samples_only_for_gated_fields(tmp_path):
    from tools.v111.transaction import Transaction
    from tools.v14r5.brief import bind
    from tools.v19.source import Source
    rtl = PIPELINE.replace('output reg [3:0] lo, hi', 'output [3:0] lo, hi, output active').replace(
        'reg [3:0] r0, r1;', '''reg [3:0] r0, r1, x, z;
assign active = ack;
assign lo = active ? x : 0;
assign hi = active ? z : 0;''').replace('lo <=', 'x <=').replace('hi <=', 'z <=')
    folder, case = fixture(tmp_path/'public', 'pipeline', rtl=rtl)
    driver, compilation, dut = bind(folder.resolve(), case)
    source = Source(folder, case, driver)
    case.update(outputs=['lo','hi','active'], expected=[0, 0x176]*4)
    trace = dict(probes=[dict(lo=0,hi=0,x=4,z=8,active=0),
                         dict(lo=4,hi=8,x=4,z=8,active=1)]*4,
                 values=[0,0x184]*4,width=9)
    tx = Transaction(source, dut, case, trace)
    assert {k.name:v[2] for k,v in tx.fields.items()} == {'x':[None,6]*4,'z':[None,7]*4}
    case['expected'][1] = 0x76
    assert not Transaction(source, dut, case, trace).fields


def test_shared_guard_with_explicit_state_condition(tmp_path):
    rtl = ENABLE.replace('if (ack) lo <= p;', '').replace('        endcase', '''        endcase
        if (ack && (st == S0)) lo <= p;''')
    public, case = fixture(tmp_path/'public', 'enable', rtl=rtl)
    extra, _ = fixture(tmp_path/'extra', 'enable', rtl=rtl, seed=2)
    result = proposals(public, case, record(public))
    assert result and result[0]['kind'] == 'joint-state-transfer-enable'
    assert check_answer(public, dict(root_cause='shared predicate', edits=result[0]['edits']),
                        extra)['status'] == 'VERIFIED'


def test_preserve_correct_lane_and_packed_range(tmp_path):
    rtl = PIPELINE.replace('reg [3:0] r0, r1;', 'reg [3:0] r0, r1; reg saved;').replace(
        'r0 <= 0;', 'r0 <= 0; saved <= 0;').replace('r0 <= p;', 'r0 <= p; saved <= ack;').replace(
        'lo <= p;', "lo <= {p[3:2],p[1:0]};").replace('hi <= q;', "hi <= saved ? q : q;")
    public, case = fixture(tmp_path/'public', 'pipeline', rtl=rtl)
    extra, _ = fixture(tmp_path/'extra', 'pipeline', rtl=rtl, seed=2)
    rows = proposals(public, case, record(public))
    assert rows and rows[0]['kind'] == 'joint-pipeline-stage'
    assert check_answer(public, dict(root_cause='lane alignment', edits=rows[0]['edits']),
                        extra)['status'] == 'VERIFIED'
