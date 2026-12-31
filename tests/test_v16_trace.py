"""Checkpoint observations must never silently become cycle or transaction IDs."""
import json
import shutil

import pytest

from tools.v14r5.packet import packet
from tools.v16 import trace, trace_demo, trace_plan, trace_sim
from tools.v16.trace_edges import EdgeLog


def observations():
    case = dict(expected=[0, 0, 0, 0], files=['a.sv', 'b.sv'])
    dep = [dict(signal='a.z', target='a.z', priority=[0, 1, 0], span=['a.sv', 7, 7]),
           dict(signal='p', target='a.z', priority=[0, 1, 1], span=['a.sv', 6, 6]),
           dict(signal='b.z', target='b.z', priority=[0, 2, 0], span=['b.sv', 7, 7])]
    t = dict(width=4, values=[0, 0, 0, 4], pins=[{'p': n} for n in (1, 1, 0, 1)],
             probes=[{'a.z': v, 'b.z': None} for v in (0, 1, 0, 2)], dependencies=dep)
    return case, t


def test_static_site_bound_to_exact_instance():
    c, t = observations()
    result = trace.actions(c, t)
    assert set(result) == {'history', 'bits', 'transition', 'contrast', 'guard'}
    assert all(len(s.encode()) <= 900 for s in result.values())
    assert 'a.sv:6-6' in result['guard'] and '#2=0 -> #3=1' in result['guard']
    assert '#0->#1 0->1, #2->#3 0->2' in result['transition']
    line = trace.probe_history(c, t, 'a.z', [0, 2, 3])
    assert 'a.sv:7-7' in line and 'b.sv' not in line and '#1' not in line
    assert not trace.probe_history(c, t, 'b.z', [2, 3])
    assert len(line.encode()) <= 740
    assert not trace.actions(c, dict(t, values=c['expected']))


@pytest.mark.parametrize('indices', ([], [4], [-1], [3, 1], [1, 1], [False], list(range(9))))
def test_bad_probe_ids(indices):
    with pytest.raises(ValueError):
        trace.probe_history(*observations(), 'a.z', indices)


def test_unknown_and_missing_source():
    c, t = observations()
    t['probes'][2]['a.z'] = None
    assert 'history' not in trace.actions(c, t)
    assert 'transition' not in trace.actions(c, t)
    t['dependencies'][0]['span'][0] = 'other.sv'
    with pytest.raises(ValueError):
        trace.probe_history(c, t, 'a.z', [1, 3])


def edges(*rows):
    blank = dict(rst=0, w=0, adr=0, ra=0, d=0, m=15, state=0, v=0, a=1, x=0, y=1,
                 req_id=0, res_id=0, flush=0)
    widths = dict.fromkeys(blank, 1)
    widths.update(adr=2, ra=2, d=4, m=4, state=2, req_id=3, res_id=3)
    return EdgeLog('tick', 'rst', widths, tuple(enumerate(dict(blank, **r) for r in rows)))


def test_merged_writes_with_other_slots_and_same_edge_write():
    log = edges(dict(rst=1), dict(w=1, d=8), dict(w=1, adr=1, d=3),
                dict(w=1, m=3, d=2), dict(w=1, d=0))
    r = log.latest(4, enable='w', write_addr='adr', read_addr='ra', data='d', mask='m')
    assert r['value'] == 10 and r['sources'] == [dict(edge=3, bits=3), dict(edge=1, bits=12)]
    r = log.latest(4, enable='w', write_addr='adr', read_addr='ra', data='d', mask='m', bits=1)
    assert r['value'] == 0 and r['sources'] == [dict(edge=3, bits=1)]


def test_same_value_enable_still_counts_as_a_write():
    log = edges(dict(rst=1), dict(w=1, d=2), dict(w=1, d=2), dict(d=7))
    assert log.latest(3, enable='w', data='d')['sources'][0]['edge'] == 2


@pytest.mark.parametrize('gap', [dict(rst=1), dict(rst=None), dict(w=None),
                                 dict(w=1, adr=None), dict(w=1, m=None), dict(w=1, d=None)])
def test_ambiguous_write_or_epoch_cannot_name_a_writer(gap):
    log = edges(dict(rst=1), dict(w=1, d=1), gap, {})
    assert log.latest(3, enable='w', data='d', mask='m',
                      write_addr='adr', read_addr='ra')['status'] == 'UNKNOWN'


def test_state_history_reset_and_unknown_bounds():
    log = edges(dict(rst=1), dict(state=0), dict(state=1), dict(state=None),
                dict(state=1), dict(state=2), dict(state=2))
    assert log.transitions(4, state='state')['status'] == 'UNKNOWN'
    assert log.transitions(6, state='state')['events'] == [dict(edge=4, before=1, after=2)]
    with pytest.raises(ValueError):
        EdgeLog('c', 'r', {'r':1}, ((0, {'r':1}), (2, {'r':0})))


def resolve(log, at):
    return log.transaction(at, req='v', ack='a', valid='x', ready='y', request_id='req_id',
                           response_id='res_id', flush='flush')


def test_identity_out_of_order_stall_and_on_edge_id_reuse():
    log = edges(dict(rst=1), dict(v=1, req_id=1), dict(v=1, req_id=2),
                dict(x=1, y=0, res_id=2), dict(v=1, x=1, res_id=2, req_id=2),
                dict(x=1, res_id=2), dict(x=1, res_id=1))
    assert resolve(log, 3)['status'] == 'UNKNOWN'
    assert resolve(log, 4)['accepted'] == 2
    assert resolve(log, 5)['accepted'] == 4
    assert resolve(log, 6)['accepted'] == 1


@pytest.mark.parametrize('gap', [dict(v=1), dict(x=1), dict(flush=1), dict(v=None),
                                 dict(x=None), dict(rst=None), dict(v=1, req_id=None)])
def test_tag_ambiguity_and_cancellation(gap):
    log = edges(dict(rst=1), dict(v=1), gap, dict(x=1))
    assert resolve(log, 3)['status'] == 'UNKNOWN'


def test_hypotheses_cannot_remove_unknown_or_win_by_all_pass():
    hypotheses = {'ok': lambda s: (0,0), 'other': lambda s: (1,1), 'unmodelled': lambda s: None}
    result = trace_plan.generate([0,1], 2, lambda s: True, hypotheses)
    assert result['unresolved'] == 2
    assert trace_plan.assess(result['plan'], [[1,1]]*2, 'ok')['status'] == 'UNKNOWN'
    del hypotheses['unmodelled']
    plan = trace_plan.generate([0,1], 2, lambda s: True, hypotheses)['plan']
    for obs in ([[0,0]]*2, [[1,0]]*2, [None, None], [[1,1]]):
        assert trace_plan.assess(plan, obs, 'ok')['status'] == 'UNKNOWN'
    assert trace_plan.assess(plan, [[1,1]]*2, 'ok')['outside_possible']
    restored = json.loads(json.dumps(plan))
    assert trace_plan.assess(restored, [[1,1]]*2, 'ok')['hypothesis'] == 'other'
    with pytest.raises(ValueError):
        trace_plan.generate(range(10), 9, lambda s: True, hypotheses)


@pytest.mark.parametrize('signal', ['tick', 'q', 'd', 'mem[0]', 'tb.dut.take', 'x; $stop;'])
def test_force_scope_only_internal_net(tmp_path, signal):
    folder = tmp_path/'packet'
    trace_demo.build(folder, [(1, 0, 2)] * 3)
    with pytest.raises(ValueError):
        trace_sim.intervene(folder, clock='tick', signal=signal, edge=1, value=0)


@pytest.mark.skipif(not all(shutil.which(t) for t in ('iverilog', 'vvp', 'bwrap')),
                    reason='isolated offline Icarus experiment')
def test_public_microexperiment(tmp_path):
    out = tmp_path/'experiment'
    result = trace_demo.run(out)
    panel = result['panel']
    assert panel['overwrite']['assessment']['hypothesis'] == 'overwrite'
    assert panel['healthy']['assessment']['status'] == 'UNKNOWN'
    assert panel['outside_distinct']['assessment']['status'] == 'UNKNOWN'
    # Accounting for imperfect identifiability matters even on a toy protocol.
    assert panel['outside_alias']['observed'] == panel['overwrite']['observed']
    assert panel['outside_alias']['assessment']['outside_possible']
    assert result['bindings']['transaction']['accepted'] == 1
    assert result['bindings']['memory']['sources'][0]['edge'] == 3
    assert result['bindings']['register']['sources'][0]['edge'] == 2
    assert result['intervention']['recovered'] == 1 and result['intervention']['regressed'] == 0
    assert result['control']['changed'] == 0 and result['simulations'] == 17
    assert result['edges']['inputs'] == packet(out/'witness')
    assert trace_sim.intervene(out/'witness', clock='tick', signal='write_en',
                               edge=3, value=1)['status'] == 'UNKNOWN'
    with pytest.raises(ValueError, match='incomplete observations'):
        trace_sim.capture(out/'witness', clock='tick', reset='clear', names=['req'], count=6)
