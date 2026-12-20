"""Small development fixtures only. Never load the confirmation labels."""
import json
import shutil

import pytest

from tools.v14r2 import panel
from tools.v14r2.evaluate import LIMITS, audit_arm, decision, score, summarize
from tools.v14r2.isolation import inputs, POLICY, read
from tools.v14r2.spectrum import batches, known, predict, validate, EvidenceStore
from tools.v14r2.worker import run


@pytest.fixture
def public(tmp_path):
    if not all(shutil.which(s) for s in ('iverilog','vvp')):
        pytest.skip('Icarus needed for the timing fixture')
    packets = panel.smoke(tmp_path/'test')
    return tmp_path/'test/public'/next(k for k,p in packets.items() if p['variant']=='plain')


def mutate(public, fn):
    case = read(public/'case.json')
    fn(case)
    (public/'case.json').write_text(json.dumps(case))


def test_logged_evidence_is_reconstructed(public):
    result = predict(public,read(POLICY))
    assert result['status']=='CONTRAST' and result['route']=='EVIDENCE'
    metrics, route = score(public,result,5)
    assert route['hit'] and metrics['H']['rank']==1
    assert result['compact']['items'][0]['support']['contrast']==4
    result['compact']['items'][0]['source']['excerpt'] = 'other'
    with pytest.raises(ValueError,match='unverified citation'):
        score(public,result,5)


@pytest.mark.parametrize('change,reason', [
    ('clock','UNSAFE_CLOCK'), ('missing','NO_WAVE'), ('unknown','UNUSABLE_WAVE'),
    ('width','UNUSABLE_WAVE'), ('minimum','INSUFFICIENT_CONTRAST'),
    ('passed','NO_FAILURE'), ('no_scope','UNUSABLE_WAVE')])
def test_fail_closed(public,change,reason):
    trace = public/'trace.vcd'
    if change=='clock':
        trace.write_text(trace.read_text().replace('! clk ', '! alt_clk '))
    if change=='missing':
        trace.rename(public.parent/'absent')
    if change=='width':
        mutate(public, lambda c:c['scenarios'][1].update(mismatch_bits=[4]))
    if change=='minimum':
        mutate(public, lambda c:c.update(scenarios=c['scenarios'][:3]))
    if change=='passed':
        mutate(public, lambda c:c.update(scenarios=c['scenarios'][::2]))
    if change=='unknown':
        trace.write_text(trace.read_text().replace('b1010 %','bx %'))
    if change=='no_scope':
        mutate(public, lambda c:c.update(scope='other.instance'))
    result=predict(public,read(POLICY))
    assert result['status']==reason and result['route']=='NATIVE' and result['compact'] is None
    if result['arms']:
        assert all(a==result['arms']['S'] for a in result['arms'].values())


def test_unsupported_manifest_stays_in_denominator(public,tmp_path):
    mutate(public,lambda c:c.update(label=1))
    target = tmp_path/'out'
    target.mkdir()
    run(public.parent,read(POLICY),target,False)
    bad = read(target/(public.name+'.json'))
    metrics,route=score(public,bad,1)
    assert bad['status']=='UNSUPPORTED' and not route['routed']
    assert all(m['top5']==m['pool']==m['two']==m['rank']==0 for m in metrics.values())


@pytest.mark.parametrize('bad', [
    {'samples':[1,1]}, {'samples':[-1]}, {'samples':[True]}, {'failed':1},
    {'failed':False,'mismatch_bits':[0]}, {'samples':[]}, {'expected':[0]},
    {'mismatch_bits':[1,1]}, {'mismatch_bits':[-1]}, {'samples':list(range(8193))}])
def test_strict_checkpoints(bad):
    case = dict(observe='q',top='cell',scope='tb.u',
                scenarios=[dict(dict(failed=True,samples=[1]),**bad)])
    with pytest.raises(ValueError):
        validate(case,LIMITS)


def test_do_not_import_labels_or_links(tmp_path):
    for name in ('case.json','unit.sv'):
        (tmp_path/name).touch()
    assert len(inputs(tmp_path))==2
    (tmp_path/'trace.vcd').symlink_to(tmp_path/'unit.sv')
    with pytest.raises(ValueError,match='unsafe'):
        inputs(tmp_path)
    (tmp_path/'truth.json').touch()
    with pytest.raises(ValueError,match='unexpected'):
        inputs(tmp_path)


def test_cannot_cherry_pick_inside_tie():
    keys=[('unit.sv',k,k) for k in range(1,8)]
    pool={k:dict(priority=(0,1 if k[1]<=6 else 2,0)) for k in keys}
    facts=dict.fromkeys(pool,None)
    groups=batches(pool,facts,'S',dict(candidates=5,unique_lines=6))
    assert groups==[dict(spans=keys[:6],tail=None),dict(spans=keys[6:],tail=1)]
    assert groups==batches(dict(reversed(list(pool.items()))),facts,'S',
                           dict(candidates=6,unique_lines=5))


def test_rank_uses_whole_tie_and_detects_reordering(public):
    pool={('unit.sv',k,k):dict(priority=(0,1,0)) for k in range(1,7)}
    facts=dict.fromkeys(pool,None)
    from tools.v14r2.spectrum import render
    groups=batches(pool,facts,'S',LIMITS)
    packets=render(EvidenceStore(public),groups,facts,LIMITS['packet_bytes'],{})
    arm=dict(groups=groups,packets=packets)
    result=dict(arms=dict.fromkeys('SFCH',arm),compact=None,status='NO_WAVE',route='NATIVE',
                evidence=[dict(span=k) for k in pool])
    metrics,_=score(public,result,1)
    assert metrics['H']['rank']==6 and not metrics['H']['top5']
    arm['packets'][0]['items'].pop()
    with pytest.raises(ValueError,match='split'):
        audit_arm(EvidenceStore(public),arm,set(pool))


def test_macro_cannot_hide_local_decline():
    rows=[]
    for a in 'SFCH':
        for k in range(6):
            for v in ('plain','renamed'):
                win = int((k==0) if a=='S' else (k!=0))
                rows.append(dict(arm=a,variant=v,pair=k,family=str(k),pool=1,first=1,two=1,
                                 rank=1 if win else 6,mrr=1 if win else 1/6,top5=win))
    summary={a:summarize([r for r in rows if r['arm']==a]) for a in 'SFCH'}
    verdict,_=decision(rows,summary)
    assert verdict['delta_macro_top5']>0 and verdict['status']=='FAIL'
    assert set(verdict['misses'])=={'0.plain.top5','0.renamed.top5'}
    with pytest.raises(ValueError,match='incomplete pair'):
        summarize(rows[:1])


def test_only_two_state_known():
    assert known('0101') and not any(known(v) for v in ('0x','1z','?',None,''))


def test_endpoint_summary_does_not_recommend_a_line(public):
    from tools.v14r2.witness import witness
    from tools.v14r2.witness_check import check
    report = witness(public)
    assert report['kind']=='ENDPOINT_OBSERVATIONS'
    assert [e['actual'] for e in report['events']]==['0000','1010']
    assert check(public,report)==2
    assert 'source' not in report and 'rank' not in report
    report['events'][1]['actual']='1111'
    with pytest.raises(ValueError):
        check(public,report)


def test_unknown_endpoint_prevents_partial_report(public):
    from tools.v14r2.witness import witness
    trace=public/'trace.vcd'
    trace.write_text(trace.read_text().replace('b1001 %','bx %'))
    with pytest.raises(ValueError,match='endpoint'):
        witness(public)


def test_sampling_strictly_before_edge(public):
    from tools.v14r2.witness import witness
    from tools.v14r2.witness_check import check
    mutate(public,lambda c:c.update(scenarios=[dict(samples=[55],failed=True)]))
    report = witness(public)
    assert report['events'][0]['actual']=='0000'
    assert check(public,report)==1
    report['events'][0]['vcd_lines']=[1,1]
    with pytest.raises(ValueError):
        check(public,report)
