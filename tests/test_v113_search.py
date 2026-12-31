"""Development examples use independent stimuli and a disjoint lexical namespace."""
import json
import re
from random import Random

import pytest

from tools.v110.replica.observer import record
from tools.v112.replica import run as previous
from tools.v113.induction import fit, grammar, proposals
from tools.v113.search import run
from tools.v113.transactions import proposals as transactions
from tools.v161.check import check_answer


def fixture(path, mode, seed, anonymous=False):
    path.mkdir()
    rng = Random(seed)
    stimuli, expected = [], []
    q = 0
    for i in range(64):
        reset = int(i in (0, 31))
        a, b, x, y = [rng.randrange(bound) for bound in (2, 2, 16, 16)]
        if mode == 'guard':
            q = 0 if reset else x if not a or b else q
        elif mode == 'joint':
            q = 0 if reset else (x ^ y) if b else q
        elif mode == 'write':
            q = 0 if reset else (x - y) % 16 if a else q
        elif mode == 'comb':
            q = (x + y) % 16
        elif mode == 'order':
            q = 0 if reset else ((x & 3) << 2 | (x >> 2)) if a else q
        else:
            raise ValueError(mode)
        expected.append(q)
        stimuli.append(f'rst={reset}; a={a}; b={b}; x={x}; y={y}; #1; clk=1; #1; clk=0; #1;'
                       f' $display("OBS %0d %b",{i},q);')
    body = ('assign q = x | y;' if mode == 'comb' else
            'always @(posedge clk) begin\n'
            '  if (rst) q <= 0;\n'
            '  else if (a) q <= x;\nend')
    output = 'wire' if mode == 'comb' else 'reg'
    design = f"""module dut0(input clk,rst,a,b,input [3:0] x,y,output {output} [3:0] q);
{body}
endmodule
"""
    bench = """module tb;
reg clk=0,rst,a,b;
reg [3:0] x,y;
wire [3:0] q;
dut0 inst(clk,rst,a,b,x,y,q);
initial begin
""" + '\n'.join(stimuli) + '\nend\nendmodule\n'
    mapping = {k: f'n{100-i}' for i, k in enumerate('clk rst a b x y q dut0'.split())} if anonymous else {}
    def rename(text):
        return re.sub(r'(?<!%)\b\w+\b', lambda m: mapping.get(m[0], m[0]), text)
    name = 'other.sv' if anonymous else 'source.sv'
    (path / name).write_text(rename(design))
    (path / 'bench.sv').write_text(rename(bench))
    case = dict(top=rename('dut0'), files=[name], observe=rename('q'), expected=expected)
    (path / 'case.json').write_text(json.dumps(case))
    return case


@pytest.mark.parametrize('mode,kind', [('guard','infer-guard'), ('write','infer-write'),
                                       ('joint','infer-event-data'), ('comb','infer-comb'), ('order','transfer-endian')])
@pytest.mark.parametrize('anonymous', [False, True])
def test_independent_stimuli(tmp_path, mode, kind, anonymous):
    path = tmp_path / 'public'
    case = fixture(path, mode, 123, anonymous)
    fixture(tmp_path / 'extra', mode, 441, anonymous)
    fn = transactions if mode == 'order' else proposals
    rows = fn(path, case, record(path))
    candidates = [r for r in rows if r['kind'] == kind]
    assert candidates
    assert any(check_answer(path, dict(edits=c['edits'], root_cause='hypothesis'),
                            tmp_path / 'extra')['status'] == 'VERIFIED' for c in candidates)


def test_public_holdback_cannot_promote_complex_rule():
    expected = [0, 1] * 8
    original = [0] * 16
    easy = expected[:8] + original[8:]
    assert fit([(1, 'a', easy), (2, 'a ^ b', expected)], expected, original) == []
    assert fit([(2, 'a ^ b', expected)], expected, original) == ['a ^ b']
    assert not fit([(1, 'a', easy)], easy, original)
    assert not fit([(1, 'a', original)], original, expected)


def test_grammar_does_not_encode_arbitrary_sample_values():
    vector = [0, 1, 2, 3] * 8
    assert all('123' not in text and 'case' not in text
               for _, text, _ in grammar([('v', 8, vector)], 8))
    assert not fit(grammar([('v', 8, vector)], 8), [123, 1, 2, 3] * 8, vector)


def test_does_not_use_wrong_original_or_solved_evidence(tmp_path):
    path = tmp_path / 'public'
    case = fixture(path, 'guard', 33)
    trace = record(path)
    assert not proposals(path, case, dict(trace, values=case['expected']))
    assert not proposals(path, case, dict(trace, pins=[]))
    assert not proposals(path, case, dict(trace, values=[12]*64))


def test_comparator_exact_and_bounded(tmp_path):
    path = tmp_path / 'public'
    fixture(path, 'guard', 123)
    trace = record(path)
    ref = previous(path, trace, cap=24)
    study = run(path, trace, compare=True, cap=24)
    assert study['decisions']['A24'] == ref['decisions']['D24']
    assert not study['errors'] and study['decisions']['D24']['selected']
    assert all(len(r['attempts']) <= 24 for r in study['decisions'].values())
    assert run(path, trace, cap=24)['decisions']['D24'] == study['decisions']['D24']
