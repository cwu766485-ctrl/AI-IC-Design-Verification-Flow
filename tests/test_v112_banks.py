"""Exercise packed lane realignment against independent Icarus stimuli."""

import json
from random import Random
import re

import pytest

from tools.v14r5.packet import packet
from tools.v14r6.observe import record
from tools.v161.check import check_answer
from tools.v19.source import identity
from tools.v112.banks import proposals


BANK = """module bank(input ck, clear, capture, stage, archive, send, audit,
    input [11:0] payload, output reg [4:0] score,
    output reg [3:0] stamp, marker);
reg [7:0] first_pair;
reg [3:0] first_middle;
reg [0:7] staged_pair;
reg [3:0] staged_top;
reg [11:0] archived;
reg initial_valid, staged_valid;
always @(posedge ck) begin
    if (clear) begin
        {first_pair, first_middle, initial_valid} <= '0;
        {staged_pair, staged_top, staged_valid} <= '0;
        {archived,score,stamp,marker} <= '0;
    end else begin
        if (capture) begin
            {first_pair, first_middle} <= {payload[11:8], payload[3:0], payload[7:4]};
            initial_valid <= 1'b1;
        end
        if (stage) begin
            staged_pair[0:3] <= first_middle;
            {staged_pair[4:7], staged_top, staged_valid}
                <= {first_pair[3:0], first_pair[7:4], initial_valid};
        end
        if (archive) archived <= {staged_top, staged_pair};
        if (send && staged_valid) begin
            score <= {1'b0,first_pair[7:4]} + {1'b0,staged_pair[0:3]};
            marker <= {staged_pair[7],staged_pair[4:6]};
            stamp <= archived[11:8] ^ archived[3:0];
        end
    end
end
endmodule
"""


def _fixture(path, seed, *, renamed=False, split=False, dynamic=False):
    path.mkdir()
    rtl = BANK
    if split:
        rtl = rtl.replace(
            '            stamp <= archived[11:8] ^ archived[3:0];',
            '        end\n        if (send && staged_valid && audit) begin\n'
            '            stamp <= archived[11:8] ^ archived[3:0];',
        ).replace('always @(posedge ck)', 'always @(posedge ck or posedge clear)')
    if dynamic:
        rtl = rtl.replace('archived[3:0]', 'archived[(audit ? 4 : 0) +: 4]')
    expected = []
    stimulus = []
    rng = Random(seed)
    first = staged = None
    score = stamp = marker = 0
    for tick in range(52):
        clear = int(tick in {0, 15, 37})
        capture, stage, archive, send, audit = (rng.getrandbits(1) for _ in range(5))
        payload = rng.getrandbits(12)
        if clear:
            first = staged = None
            score = stamp = marker = 0
        else:
            if send and staged is not None:
                top = staged >> 8
                middle = staged >> 4 & 15
                bottom = staged & 15
                score = top + middle
                marker = (bottom >> 1) | ((bottom & 1) << 3)
                if audit or not split:
                    stamp = top ^ bottom
            if stage:
                staged = first
            if capture:
                first = payload
        expected.append((score << 8) | (stamp << 4) | marker)
        stimulus.append(
            f'clear={clear}; capture={capture}; stage={stage}; archive={archive}; '
            f'send={send}; audit={audit}; payload={payload}; '
            '#1; ck=1; #1; ck=0; #1; $display("OBS %0d %b",index,word); index=index+1;'
        )
    bench = '''module tb;
reg ck=0, clear=0, capture, stage, archive, send, audit;
reg [11:0] payload;
wire [4:0] score;
wire [3:0] stamp, marker;
wire [12:0] word = {score,stamp,marker};
integer index=0;
bank unit(.ck(ck),.clear(clear),.capture(capture),.stage(stage),.archive(archive),
          .send(send),.audit(audit),.payload(payload),.score(score),.stamp(stamp),.marker(marker));
initial begin
''' + '\n'.join(stimulus) + '\nend\nendmodule\n'
    names = ('bank ck clear capture stage archive send audit payload score stamp marker first_pair '
             'first_middle staged_pair staged_top archived initial_valid staged_valid').split()
    renames = {name: f'x_{19 * i + 73:x}' for i, name in enumerate(names)} if renamed else {}
    rtl, bench = [re.sub(r'\b\w+\b', lambda word: renames.get(word[0], word[0]), text)
                  for text in (rtl, bench)]
    top = renames.get('bank', 'bank')
    outputs = [renames.get(name, name) for name in ('score', 'stamp', 'marker')]
    filename = top + '.sv'
    case = dict(top=top, observe=outputs[0], files=[filename], expected=expected, outputs=outputs)
    (path / filename).write_text(rtl)
    (path / 'bench.sv').write_text(bench)
    (path / 'case.json').write_text(json.dumps(case))
    return path, case


@pytest.mark.parametrize('renamed,split', [(False, False), (True, False), (True, True)])
def test_bank_alignment_across_ranges_and_registers(tmp_path, renamed, split):
    public, case = _fixture(tmp_path / 'public', 572, renamed=renamed, split=split)
    extra, _ = _fixture(tmp_path / 'extra', 836, renamed=renamed, split=split)
    seal = packet(public)
    trace = record(public)
    assert trace['values'] != case['expected']
    found = proposals(public, case, trace)
    assert found == proposals(public, case, trace)
    assert len(found) <= 160 and len({identity(row['edits']) for row in found}) == len(found)
    selected, = found
    assert selected['kind'] == 'bank-stage-align'
    assert len(selected['edits']) == 2 and selected['reasons']
    answer = dict(root_cause='Use the same staged payload for every field.', edits=selected['edits'])
    assert check_answer(public, answer, extra)['status'] == 'VERIFIED'
    assert packet(public) == seal


def test_reject_dynamic_slice(tmp_path):
    public, case = _fixture(tmp_path / 'public', 572, dynamic=True)
    assert proposals(public, case, record(public)) == []
