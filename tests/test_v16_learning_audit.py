"""Audit helpers use synthetic input only, never train or dispatch a model."""
from itertools import product
from random import Random

import pytest

from tools.v16.learning_audit import (
    binary_info, decisions, family_interval, groups, normalized, public_summary, reconstruct, score,
)


def test_group_checks_reject_pair_and_family_leakage():
    families = [f'f{i}' for i in range(30)]
    parts = dict(train=families[:18],validation=families[18:24],test=families[24:])
    records = [dict(id=(f,i,v),family=f,pair=(f,i),variant=v)
               for f,i,v in product(families,range(34),('named','anonymous'))]
    assert groups(parts,records)['f27'] == 'test'
    records[1]['family'] = 'f27'
    with pytest.raises(ValueError,match='pair'):
        groups(parts,records)
    parts['test'][-1]='f0'
    with pytest.raises(ValueError,match='overlap'):
        groups(parts,records)


def test_exact_resampling_with_signed_differences():
    r=family_interval([1,-1],denominator=2)
    assert r == dict(draws=4,mean=0,ci95=[-50,50],leave_one_range=[-50,50])
    assert family_interval([2]*6,denominator=4)['draws'] == 46656
    with pytest.raises(ValueError):
        family_interval([34])


def test_renames_have_identical_sources_and_features():
    canonical, features = set(), set()
    for c,r,x,z in [('clk','reset','datum','response'),('i1','i2','i3','i4')]:
        case=dict(expected=[0,1,2,3],outputs=[z])
        trace=dict(probes=[{z:v} for v in (0,1,2,4)],pins=[{x:0}]*4,values=[0,1,2,4],
                   dependencies=[dict(signal=x,target=z,priority=[0,1,0])])
        rtl=f'module core(input {c}, {r}, {x}, output {z}); assign {z} = {x}; endmodule'
        canonical.add(normalized(dict(trace=trace,rtl=rtl)))
        choices=reconstruct(case,trace)
        features.add(tuple((ids,tuple(vec)) for name,ids,vec in choices))
        assert all(len(v)==24 for _,_,v in choices)
    assert len(canonical) == len(features) == 1
    assert binary_info({1,2},{1,2},4)==1.0 and binary_info({1,2},{0,2},4)==0.0


def test_tree_precision_ties_and_unknowns():
    # A double just above 0.5 rounds back to 0.5 before crossing the tree root.
    model=dict(trees=[[0,0.5,1.,-1.]],base=0.,rate=.5)
    vector=[.5+1e-9]+[0.]*23
    assert score(vector,model)==.5
    actions=[('u',(0,),vector),('v',(1,),vector)]
    result,ties=decisions(actions,Random(42),model)
    assert result[-1]==0 and ties['learned']==[0,1]
    assert decisions([],Random(42),model)[0]==[-1]*4


def test_published_score_and_interval_replay():
    summary=public_summary()
    assert summary['test']['learned_minus_fixed']['family_counts']==[6,4,8,10,4,4]
    assert summary['test']['learned_minus_fixed']['ci95']==[12.7451,23.5294]
