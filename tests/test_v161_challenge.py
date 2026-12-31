from copy import deepcopy
from pathlib import Path

import pytest

from tools.v161 import challenge as ch


def test_panel_is_immutable_and_exercises_hold():
    rows=ch.panel()
    assert len(rows)==1024 and ch.fingerprint(rows)==ch.PANEL
    assert {b for e,b in rows[:256] if e}==set(range(256))
    for i in range(256,512,32):
        chunk=rows[i:i+32]
        assert len({b for e,b in chunk})==1
        assert [e for e,b in chunk]==[1]*16+[0]*16
    assert rows[788]==(1,0x34)


def test_public_candidate_group_dedup_and_incomplete_pass_rejection():
    old={n:dict(public=1,first=0) for n in ch.PLANS}
    frozen=dict(choices={n:dict(tried=[0],passing=[0],first=0) for n in ch.PLANS},
                candidates={'0':dict(edit=dict(line=12),result=dict(status='PASS',mismatches=0,tree='t'))})
    assert ch.group(frozen,old)=={'t':dict(edit=dict(line=12),plans=list(ch.PLANS))}
    extra=deepcopy(frozen)
    extra['candidates']['1']=dict(edit=dict(line=2),result=dict(status='PASS',mismatches=0,tree='other'))
    with pytest.raises(ValueError,match='unaccounted pass'):
        ch.group(extra,old)
    frozen['choices'][ch.PLANS[1]]['passing']=[]
    with pytest.raises(ValueError,match='changed choices'):
        ch.group(frozen,old)


def test_third_panel_public_receipt_and_missing_pairs():
    report=ch.read(Path(__file__).resolve().parents[1]/'docs/v1.6.1/challenge.json')
    assert (report['manifest'],report['selection'],report['heldback'],report['panel'])==(
        ch.MANIFEST,ch.SELECTION,ch.RESULTS,ch.PANEL)
    rows=report['rows']
    assert report['summary']==ch.summarize(rows)
    assert len({r['id'] for r in rows})==48
    assert all(not r['clean']['failures'] and r['fault']['failures']>0 for r in rows)
    with pytest.raises(ValueError,match='pair mismatch'):
        ch.summarize(rows[:-1])
    # A matching scope does not imply the same semantics.
    losses=[(r['family'],x['failures']) for r in rows for x in r['patches'] if x['failures']]
    assert losses==[('debouncer',3)]*2


def test_alias_equivalence_includes_candidate_text():
    record=ch.read(Path(__file__).resolve().parents[1]/'docs/v1.6.1/challenge.json')
    rows=record['rows']
    changed=next(p for r in rows for p in r['patches'])
    changed['normalized']='altered'
    for name in changed['plans']:
        assert ch.summarize(rows)['strategies'][name]['same_pairs']==23
