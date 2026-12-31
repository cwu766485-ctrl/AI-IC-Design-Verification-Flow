"""Source citations stay with V1.5. Policy edges must be real signal reads."""
from copy import deepcopy
import json

import pytest

from tools.v14r5.packet import packet
from tools.v16.policy import options
from tools.v16.trace_graph import graph_trace


def source(root):
    (root/'leaf.sv').write_text('''module leaf(input a, b, output z);
wire n = a ? b : 0;
assign z = n;
endmodule
''')
    (root/'wrapper.sv').write_text('''module wrapper(input tick,a,b,output z);
wire x, y;
reg prior;
leaf first(a, b, x);
leaf other(b, a, y);
always @(posedge tick) if (x) prior <= prior ^ y;
assign z = prior | x;
endmodule
''')
    (root/'bench.sv').write_text('''module tb;
wire q;
wrapper dut(1'b1,1'b0,1'b1,q);
endmodule
''')
    case = dict(files=['leaf.sv','wrapper.sv'], top='wrapper', observe='z', expected=[0])
    (root/'case.json').write_text(json.dumps(case))
    taps = ['first.n','prior','z','other.n']
    trace = dict(inputs=packet(root), root='tb.dut', probes=[dict.fromkeys(taps, 1)], values=[1],
                 dependencies=[dict(signal=n, target=n, priority=[0,1,0], span=[f, a, a])
                               for n,f,a in [('first.n','leaf.sv',2), ('prior','wrapper.sv',6),
                                             ('z','wrapper.sv',7)]])
    return case, trace


def test_read_topology_adapts_to_real_sources(tmp_path):
    case, trace = source(tmp_path)
    saved = deepcopy(trace)
    result = graph_trace(tmp_path, case, trace)
    assert saved == trace and saved['dependencies'] != result['dependencies']
    assert all(result[k] is v for k,v in trace.items() if k != 'dependencies')
    edges = {(d['signal'], d['target'], d['priority'][2]) for d in result['dependencies']}
    assert ('first.a','first.n',1) in edges and ('first.b','first.n',0) in edges
    assert ('a','first.a',0) in edges and ('first.z','x',0) in edges
    assert ('prior','prior',0) in edges and ('x','prior',1) in edges
    assert ('z','z',0) not in edges and ('first.n','first.n',0) not in edges
    assert all(not n.startswith('tb.') for a,b,_ in edges for n in (a,b))
    choices = {a.signal: a for a in options(case, result)}
    assert set(choices) == {'first.n','prior','z'}
    assert choices['prior'].features[4] == 1 and choices['z'].features[4] == 0
    assert 0 < choices['first.n'].features[0] < 1


def test_graph_refuses_unsealed_inputs_and_cross_instance(tmp_path):
    case, trace = source(tmp_path)
    with pytest.raises(ValueError, match='scope'):
        graph_trace(tmp_path, case, dict(trace, root='tb.other'))
    with pytest.raises(ValueError, match='input'):
        graph_trace(tmp_path, dict(case, expected=[1]), trace)
    (tmp_path/'wrapper.sv').write_text('module wrapper(); endmodule')
    with pytest.raises(ValueError, match='input'):
        graph_trace(tmp_path, case, trace)
