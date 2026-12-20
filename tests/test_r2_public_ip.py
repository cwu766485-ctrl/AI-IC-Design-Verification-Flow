"""Self-contained public-IP checks. Never require an external repository for unit tests."""
from hashlib import sha256

import pytest

from tools.v14r2 import public_ip as ip


def observations(kind):
    tick = 5
    result = []
    for scenario in ip._transactions(kind):
        tick += 10
        for _,expected in scenario:
            result.append(f'OBS {tick} {expected:04b}')
            tick += 10
    return result


def test_registered_lineage_sites_and_opaque_names():
    cases = list(ip._cases())
    assert ip.PLAN['independent_sources']==1
    assert len(cases)==len(set(row[0] for row in cases))==32
    assert all(len(row[0])==24 for row in cases)
    assert len({row[-1]['pair'] for row in cases})==16
    assert len({(k,site[0]) for _,k,site,*_ in cases})==16


@pytest.mark.parametrize('kind',['arbiter','credit'])
def test_only_first_pre_edge_divergence_is_exposed(kind):
    rows = observations(kind)
    assert ip._status({'scenarios':ip._samples('\n'.join(rows),kind)})=='UNDETECTED'
    for i,flip in [(2,5),(4,2)]:
        prefix,bits = rows[i].rsplit(' ',1)
        rows[i] = f'{prefix} {int(bits,2)^flip:04b}'
    scenarios = ip._samples('\n'.join(rows),kind)
    assert scenarios[0]==dict(samples=[15,25,35], failed=True,mismatch_bits=[0,2])
    assert len(scenarios[1]['samples'])==8 and not scenarios[1]['failed']
    assert ip._status({'scenarios':scenarios})=='MIXED'


@pytest.mark.parametrize('damage',['missing','unknown','wrong_timing'])
def test_malformed_observation_rejected(damage):
    rows = observations('credit')
    if damage=='missing':
        rows.pop()
    if damage=='unknown':
        rows[0]='OBS 15 1x01'
    if damage=='wrong_timing':
        rows[0]='OBS 14 1111'
    with pytest.raises(ValueError):
        ip._samples('\n'.join(rows),'credit')


def test_credit_transaction_conservation():
    for sequence in ip._transactions('credit'):
        outstanding = [0]*4
        for (give,addr,take,selected),observed in sequence:
            assert observed==sum(1<<i for i,n in enumerate(outstanding) if n<2)
            if give:
                assert outstanding[addr]>0
            if take:
                assert outstanding[selected]<2
            outstanding[addr]-=give
            outstanding[selected]+=take
            assert all(0<=v<=2 for v in outstanding)


def test_arbiter_priority_wrap_and_hold():
    for sequence in ip._transactions('arbiter'):
        order = [0,1,2,3]
        for (request,update,ack),observed in sequence:
            winner = next((i for i in order if request>>i & 1),None)
            assert observed==(1<<winner if winner is not None else 0)
            if ack:
                index = order.index(winner)+update
                order = order[index:]+order[:index]


def test_single_render_preserves_token_equality_and_layout():
    example = 'module m(input wire up, output wire signal);\nassign signal=up;\nendmodule\n'
    fresh,aliases = ip._anonymous(example)
    assert all(fresh.count(aliases[s])==2 for s in ('up','signal'))
    assert fresh.count('\n')==example.count('\n')
    assert ' up' not in fresh and ' signal' not in fresh


def test_tampered_origin_is_never_read(monkeypatch):
    calls = []
    def fake(args,**kwargs):
        calls.append(args)
        return b'https://invalid.local/unrelated.git\n'
    monkeypatch.setattr(ip.subprocess,'check_output',fake)
    with pytest.raises(ValueError,match='unverified'):
        ip._upstream()
    assert len(calls)==1


def test_tampered_license_is_never_used(monkeypatch):
    values = iter([ip.PLAN['source'].encode(),b'an unrelated license'])
    monkeypatch.setattr(ip.subprocess,'check_output',lambda *args,**kwargs:next(values))
    with pytest.raises(ValueError,match='wrong upstream blob'):
        ip._upstream()


def test_tampered_design_is_never_used(monkeypatch):
    fake_license = b'test license'
    monkeypatch.setitem(ip.PLAN,'license_sha256',sha256(fake_license).hexdigest())
    values = iter([ip.PLAN['source'].encode(),fake_license,b'wrong source'])
    monkeypatch.setattr(ip.subprocess,'check_output',lambda *args,**kwargs:next(values))
    with pytest.raises(ValueError,match='wrong upstream blob'):
        ip._upstream()
