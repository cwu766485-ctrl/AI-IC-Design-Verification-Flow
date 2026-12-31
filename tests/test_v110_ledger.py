"""The public feedback is recountable without downloading any third-party RTL."""
import csv
import io
import json
import shutil

import pytest

from tools.v110.replica.recount import ledger,read,ROOT,robustness,study


def test_injected_and_natural_evidence_never_pool():
    pins=read(ROOT/'pins.json')
    writer=csv.writer(io.StringIO())
    natural=study('natural',['c','d'],'independence',148,ROOT,pins,writer)
    injected=study('injected',['inject'],'injection-audit',154,ROOT,pins,writer)
    assert natural['n']==6 and natural['errors']==2
    assert injected['n']==3 and injected['errors']==0
    assert not natural['comparison']['192']['distributed_gain']
    assert not injected['comparison']['192']['distributed_gain']
    assert injected['comparison']['24']['losses']==1
    assert len(robustness(ROOT))==5


@pytest.mark.parametrize('mutation',['missing','inflate','label','seal'])
def test_redacted_scores_fail_closed(tmp_path,mutation):
    pins=read(ROOT/'pins.json')
    for suffix in ('.json','-seal.json','-preflight.json'):
        shutil.copyfile(ROOT/('c'+suffix),tmp_path/('c'+suffix))
    path=tmp_path/'c.json'
    data=read(path)
    item=next(r for r in data['rows'].values() if 'arms' in r)
    if mutation=='missing':
        data['rows'].pop(next(iter(data['rows'])))
    if mutation=='inflate':
        item['arms']['rebuild192']['passed']=True
    if mutation=='label':
        item['profile']='use-private'
    if mutation=='seal':
        (tmp_path/'c-seal.json').write_bytes(b'{}')
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        ledger('c',pins,tmp_path)


def test_local_transfer_aggregate_not_influenced_by_development():
    from tools.v17.stats import compare,mapping
    projects={'A':'owner1/p','B':'owner2/q','C':'owner3/r'}
    _,pairs=mapping(projects)
    base=dict.fromkeys(projects,False)
    for winners,min_delta in [('A',0),('AB',50)]:
        alt={key:key in winners for key in base}
        assert compare(pairs,alt,base)['min_leave_one_family_out_pp']==min_delta
