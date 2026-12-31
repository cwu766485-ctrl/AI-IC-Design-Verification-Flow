"""Offline FIFO experiment. All design assumptions and fault labels stay here."""
import argparse
from functools import partial
import json
from pathlib import Path

from tools.v14r2.spectrum import require
from tools.v14r5.packet import measure, packet
from tools.v14r6.observe import record
from tools.v16.trace import actions, probe_history
from tools.v16.trace_plan import generate, assess
from tools.v16.trace_sim import capture, intervene


RTL = """module queue(input tick, clear, req, drain, input [3:0] d,
             output take, valid, output [3:0] q);
reg [3:0] mem [0:1];
reg [3:0] last;
reg h, t;
reg [1:0] phase;
wire pop = drain && valid;
assign take = phase != 2 || pop;
wire accept = req && take;
wire write_en = req;
assign valid = phase != 0;
assign q = valid ? mem[h] : 0;
always @(posedge tick)
  if (clear) begin
    phase <= 0; h <= 0; t <= 0; last <= 0;
  end else begin
    if (accept) last <= d;
    if (write_en) mem[t] <= d;
    if (accept) t <= !t;
    if (pop) h <= !h;
    case ({accept,pop})
      2'b10: phase <= phase+1;
      2'b01: phase <= phase-1;
      default: phase <= phase;
    endcase
  end
endmodule
"""


def predict(stimulus, *, mode='contract'):
    """Small public models. The compiler and planner never get a reference RTL."""
    q, values, blocked = [], [], None
    for req, drain, word in stimulus:
        if mode == 'protocol' and blocked is not None and (req, word) != (1, blocked):
            return None
        pop = bool(drain and q)
        accepted = req and (len(q) < 2 or pop)
        blocked = word if req and not accepted else None
        if pop:
            q.pop(0)
        if accepted:
            q.append(word)
        elif blocked is not None and mode == 'overwrite':
            q[0] = word
        elif blocked is not None and mode == 'advance':
            q.reverse()
        head = q[0] if q else 0
        if mode == 'invert' and q:
            head ^= 1
        values.append((int(len(q) < 2 or drain) << 5) | (int(bool(q)) << 4) | head)
    return tuple(values)


def build(folder, stimulus, rtl=RTL):
    folder.mkdir()
    (folder/'queue.sv').write_text(rtl)
    lines = ['module tb;', 'reg tick=0, clear=1, req=0, drain=0; reg [3:0] d=0;',
             'wire [5:0] sample; integer i;',
             'queue dut(tick,clear,req,drain,d,sample[5],sample[4],sample[3:0]);',
             'initial begin #2 tick=1; #2 tick=0; clear=0;']
    for i, (req, drain, word) in enumerate(stimulus):
        lines += [f'  req={req}; drain={drain}; d={word}; i={i}; #2 tick=1;',
                  '  #2 $display("OBS %0d %b",i,sample); tick=0;']
    lines += ['#2; end', 'endmodule']
    (folder/'bench.sv').write_text('\n'.join(lines)+'\n')
    case = dict(files=['queue.sv'], top='queue', expected=predict(stimulus),
                observe='q', outputs=['take','valid','q'])
    (folder/'case.json').write_text(json.dumps(case))
    return case


def run(out):
    out.mkdir(mode=0o700, parents=True)
    letters = [(0,0,0), (0,1,0), (1,0,1), (1,0,2), (1,1,1), (1,1,2)]
    plan = generate(letters, 5, lambda seq: predict(seq, mode='protocol') is not None,
                    {m: partial(predict, mode=m) for m in ('contract', 'overwrite', 'advance', 'invert')})
    (out/'plan.json').write_text(json.dumps(plan, indent=2)+'\n')
    # A 4-bit word not represented by the two-word action alphabet exposes
    # an intentional open-set collision. All outcomes stay in the report.
    panel = {}
    for label, rtl in {
        'overwrite': RTL,
        'healthy': RTL.replace('write_en = req', 'write_en = accept'),
        'outside_distinct': RTL.replace('mem[t] <= d;', "mem[t] <= d + 4'd3;"),
        'outside_alias': RTL.replace('write_en = req', "write_en = req && d != 4'd3"),
    }.items():
        observed, seals = [], []
        for i, action in enumerate(plan['plan']):
            test = out/f'{label}-{i}'
            build(test, action['stimulus'], rtl=rtl)
            raw, _ = measure(test)
            observed.append(raw)
            seals.append(packet(test))
        panel[label] = dict(observed=observed, inputs=seals,
                            assessment=assess(plan['plan'], observed, 'contract'))

    # Exercise the read-before-write case. The third request is held stable
    # during backpressure. Pop and enqueue become simultaneous at edge 4.
    witness = [(1,0,1), (1,0,2), (1,0,3), (1,1,3), (0,1,0), (0,0,0)]
    folder = out/'witness'
    case = build(folder, witness)
    raw, _ = measure(folder)
    trace = record(folder)
    require(trace['values'] == raw and packet(folder) == trace['inputs'], 'probe drift')
    samples = actions(case, trace)
    probes = [probe_history(case, trace, signal, [0, 1, 2, 3]) for signal in trace['probes'][0]]
    log, proof = capture(folder, clock='tick', reset='clear', count=1+len(witness),
                         names=['phase','accept','req','take','valid','drain','d',
                                'write_en','h','t','last','q'])
    checks = dict(
        register=log.latest(4, enable='accept', data='d'),
        memory=log.latest(4, enable='write_en', data='d', write_addr='t', read_addr='h'),
        fsm=log.transitions(4, state='phase'),
        transaction=log.transaction(4, req='req', ack='take', valid='valid', ready='drain'))
    require(checks['register']['value'] == log.rows[4][1]['last']
            and checks['memory']['value'] == log.rows[4][1]['q'], 'edge prediction drift')
    effect = intervene(folder, clock='tick', signal='write_en', edge=3, value=0)
    irrelevant = intervene(folder, clock='tick', signal='write_en', edge=4, value=0)
    report = dict(schema=1, study='single two-slot FIFO mechanism check; no model',
                  plan=plan, panel=panel, edges=proof,
                  logs=log.rows, bindings=checks, intervention=effect, control=irrelevant,
                  checkpoint_actions=samples, indexed_probes=[s for s in probes if s],
                  simulations=len(panel)*len(plan['plan'])+3+effect['simulations']+irrelevant['simulations'])
    (out/'report.json').write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    result = run(parser.parse_args().out)
    print(json.dumps(dict(bindings=result['bindings'], simulations=result['simulations'],
                          panel={k: v['assessment'] for k, v in result['panel'].items()})))
