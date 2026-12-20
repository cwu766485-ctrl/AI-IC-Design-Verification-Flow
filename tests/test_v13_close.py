"""Falsify shortcut paths to a positive result."""
from copy import deepcopy

import pytest

from tools.v13.close import ARMS, measurements, metrics_ok, validate_scope


def panel():
    return {f'{f}-{i}-{v}':dict(set='panel',family=f,pair=f'{f}-{i}',target=i+1,variant=v)
            for f in range(8) for i in range(4) for v in ('plain','renamed')}


@pytest.mark.parametrize('problem',['empty','variant','site','pair','family','duplicate'])
def test_unpaired_or_selected_data(problem):
    rows = panel()
    assert len(validate_scope(rows,'panel')) == 32
    if problem == 'empty':
        rows.clear()
    elif problem == 'variant':
        del rows['0-0-plain']
    elif problem == 'pair':
        del rows['0-0-plain'],rows['0-0-renamed']
    elif problem == 'duplicate':
        rows['extra'] = rows['0-0-plain']
    elif problem == 'site':
        rows['0-0-plain']['target'] = 2
    else:
        rows['0-0-plain']['family'] = 1
    with pytest.raises(ValueError):
        validate_scope(rows,'panel')


def fallback():
    q = dict(bytes=100,citation_failures=0,citation_checks=0,citations=[])
    arm = dict(spans=[['unit.sv',1,1]],audit=dict(groups=[]),replies=[q]*3)
    return dict(fallback=True,arms={k:deepcopy(arm) for k in ARMS})


def test_abstentions_remain():
    d = fallback()
    label = dict(set='panel',target=2,family='fixture')
    row = measurements(d,label)
    assert row['fallback'] and not row['contrast']['two']
    d['arms']['contrast']['spans'][0][2] = 2
    with pytest.raises(ValueError,match='fallback drift'):
        measurements(d,label)


@pytest.mark.parametrize('field,value', [('pool',89),('top5',79),('two',79),('mrr',0.599)])
def test_offline_limits(field,value):
    row = dict(n=100,two_losses=0,contrast=dict(pool=90,top5=80,two=80,mrr=0.6))
    assert metrics_ok(row)
    assert not metrics_ok(dict(row,two_losses=1))
    row['contrast'][field] = value
    assert not metrics_ok(row)
