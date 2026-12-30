"""Structural and reference-only checks for the R3 synthetic collection."""
from dataclasses import replace
import shutil

import pytest

from tools.v12.transfer.simulate import run_sv
from tools.v14r3 import fresh


@pytest.mark.parametrize('core',fresh.CORES,ids=lambda c:c.name)
def test_fresh_split(core):
    public,hidden = fresh._windows(core)
    assert len(set(public))==len(set(hidden))==32
    assert not set(public).intersection(hidden)
    assert fresh._windows(core)==(public,hidden)
    assert all(len(seq)>=1 if core.clocked else len(seq)==1 for seq in public+hidden)
    assert all(0<=v<(1<<core.input_bits) for seq in public+hidden for v in seq)
    assert all(0<=core.model(seq)<(1<<core.output_bits) for seq in public+hidden)
    assert len(fresh._SITE.findall(core.text))==6
    assert len([s for s in core.text.splitlines() if fresh._SITE.search(s)])==6


@pytest.mark.parametrize('core',fresh.CORES,ids=lambda c:c.name)
def test_no_expected_values_in_stimulus(core):
    # Flip all expected values. Neither testbench nor DUT can change.
    inverted = replace(core,model=lambda words:core.model(words)^1)
    for base,other in zip(fresh._renderings(core),fresh._renderings(inverted),strict=True):
        for field in ('clean','bench','hidden_bench','top','observe'):
            assert base[field]==other[field]
        for field in ('expected','hidden_expected'):
            assert all(a!=b for a,b in zip(base[field],other[field],strict=True))


@pytest.mark.parametrize('core',fresh.CORES,ids=lambda c:c.name)
def test_alias_integrity(core):
    ref,anonymous = fresh._renderings(core)
    assert ref['top']==core.name
    assert ref['observe'] in ref['clean'] and anonymous['observe'] in anonymous['clean']
    assert anonymous['top'] in anonymous['bench'] and anonymous['top'] in anonymous['hidden_bench']
    for key in ('clean','bench','hidden_bench'):
        before = [w for _,w in fresh._identifiers(ref[key])]
        after = [w for _,w in fresh._identifiers(anonymous[key])]
        assert not set(before).intersection(after)
        assert after==[fresh._alias(core,w) for w in before]
        assert ref[key].count('\n')==anonymous[key].count('\n')
        assert '«' not in ref[key] and '»' not in ref[key]
        assert '//' not in ref[key] and '/*' not in ref[key]


@pytest.mark.skipif(not all(shutil.which(exe) for exe in ('iverilog','vvp')),reason='Icarus required')
@pytest.mark.parametrize('core',fresh.CORES,ids=lambda c:c.name)
def test_reference_icarus(tmp_path,core):
    for row in fresh._renderings(core):
        for phase in ('','hidden_'):
            destination = tmp_path/(row['variant']+phase)
            result = run_sv(row['clean'],row[phase+'bench'],destination)
            assert result['ok']
            assert result['stdout'].splitlines()==[
                f'OBS {i} {v:0{core.output_bits}b}' for i,v in enumerate(row[phase+'expected'])]


def test_contract_boundary_examples():
    assert fresh._byte_mask((63,)) == 0x7f80
    assert fresh._pixel_distance((0xffff0000,))==60
    assert fresh._shadow((0x3a5,0x400,0x307,0x800,0x400)) == 0xa5
    assert fresh._debounce((3,3,1,3,2,2))==1
    assert fresh._debounce((3,3,1,3,2,2,2))==0
    assert fresh._carrier((33,)*6)==1
    assert fresh._display((0x11,))==0x30
    assert fresh._display((0x21,))==0x7f
