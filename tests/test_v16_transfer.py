"""Audit the serialized evidence, independently of model inference."""
from hashlib import sha256

import pytest

from tools.v14r2.spectrum import encoded
from tools.v16.trace import actions, probe_history
from tools.v16.transfer import base_sites, fixed, score, supplemental


def sample():
    case = dict(expected=[0,0,0,0,0],files=['dut.sv'])
    trace = dict(width=8,values=[0,0,0,0,1],
                 probes=[dict(q=x) for x in [1,2,0,1,3]],
                 pins=[dict(active=i%2) for i in range(5)],
                 dependencies=[dict(signal='q',target='q',span=['dut.sv',2,3],priority=[0,0,0]),
                               dict(signal='active',target='q',span=['dut.sv',1,1],priority=[0,1,1])])
    sites = {('q','q',False,'dut.sv:2-3'),('active','q',True,'dut.sv:1-1')}
    return case,trace,sites


@pytest.mark.parametrize('kind',['bits','contrast','transition','history','guard'])
def test_read_bound_observations(kind):
    case, trace, sites = sample()
    extra = actions(case,trace)[kind]
    info = dict(observations=[kind])
    follow, guard, n = supplemental(extra,info,trace,case,sites)
    assert not follow and n > 0
    assert guard == ({('dut.sv',1)} if kind=='guard' else set())
    with pytest.raises(ValueError):
        supplemental(extra+' edited',info,trace,case,sites)


def test_exact_probe_and_static_sites():
    case,trace,sites = sample()
    text = probe_history(case,trace,'q',[1,4])
    info = dict(follow_up='q',sampled=[1,4])
    lines, _, count = supplemental(text,info,trace,case,sites)
    assert lines == {('dut.sv',i) for i in range(1,4)} and count == 0
    for invalid in (text.replace('#1=2','#1=4'),text.replace('2-3','2-4'),
                    text.replace('assignment','condition'),text+'\ngarbage'):
        with pytest.raises(ValueError):
            supplemental(invalid,info,trace,case,sites)


def test_no_invented_original_delta():
    _,trace,sites = sample()
    assert base_sites('q 1->3 write for q dut.sv:2-3',sites,trace,4,0)=={('dut.sv',2),('dut.sv',3)}
    with pytest.raises(ValueError):
        base_sites('q 3->1 write for q dut.sv:2-3',sites,trace,4,0)


def test_static_reference_does_not_increment_numbered_coverage(tmp_path):
    (tmp_path/'dut.sv').write_text('same\nbad\n')
    common = {('dut.sv',1)}
    extra = {('dut.sv',2)}
    outputs = {a:({},common,set(),extra if a!='B' else set(),set(),(None,[])) for a in 'BCD'}
    row = score(tmp_path,({},outputs),lambda:[('dut.sv',b'same\ngood\n')])
    assert row['D']['source_hits']==row['C']['source_hits']==row['B']['source_hits']==0
    assert row['D']['new_static_only_hits']==row['C']['selected_static_hits']==1
    assert row['B']['selected_static_hits']==0 and row['D']['source_misses']==1


def test_fixed_reference_is_tree_bound(tmp_path):
    src = tmp_path/'private'/'rtl'
    src.mkdir(parents=True)
    (src/'design.sv').write_bytes(b'some RTL')
    seal = sha256(encoded({'design.sv':sha256(b'some RTL').hexdigest()})).hexdigest()
    assert fixed(tmp_path,['design.sv'],seal)==[('design.sv',b'some RTL')]
    (src/'design.sv').write_bytes(b'drift')
    with pytest.raises(ValueError):
        fixed(tmp_path,['design.sv'],seal)


def test_control_and_learned_static_reference_turnover(tmp_path):
    (tmp_path/'dut.sv').write_text('a\nb\nc\n')
    before = {('dut.sv',1),('dut.sv',2)}
    after = {('dut.sv',2),('dut.sv',3)}
    outputs = {a:({},set(),set(),refs,set(),(None,[]))
               for a,refs in zip('BCD',(set(),before,after))}
    row = score(tmp_path,({},outputs),lambda:[('dut.sv',b'x\ny\nz\n')])
    assert row['selected_gains_vs_C']==row['selected_losses_vs_C']==1
    assert row['D']['selected_static_misses']==1
    assert row['D']['source_hits']==0 and row['D']['new_static_only_hits']==2
