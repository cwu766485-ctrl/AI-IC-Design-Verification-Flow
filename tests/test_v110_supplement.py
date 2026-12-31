"""The evaluator's diagnostics never change the sealed verdict."""
from hashlib import sha256
import json
import shutil

import pytest

from tools.v14r2.spectrum import encoded
from tools.v161.repair import apply_answer
from tools.v110.guard_audit import compare_guards
from tools.v110.replica.byte_replay import CHUNK, DIVISORS, fixture
from tools.v110.replica.recount import ROOT, read


def test_all_bytes_are_covered_by_actual_selections():
    extra = read(ROOT/'byte-replay.json')
    source = read(ROOT/'f.json')['rows'][extra['id']]
    assert set(extra['selected']) == {a['selected'] for a in source['arms'].values() if a.get('selected')}
    starts = [(d, i) for d in DIVISORS for i in range(0, 256, CHUNK)]
    assert starts == [(r['divisor'], r['first_byte']) for r in extra['rows']]
    for row in extra['rows']:
        bench, expected = fixture(row['divisor'], row['first_byte'])
        assert len(expected) == row['points'] and row['count'] == CHUNK
        assert sha256(bench.encode()).hexdigest() == row['bench']
        assert sha256(encoded(expected)).hexdigest() == row['expected']
        obs = row['observations']
        assert set(obs) == {'parent', 'upstream', *extra['selected']}
        for name, result in obs.items():
            assert (result['errors'] == 0) == (result['sha256'] == row['expected']) == (name != 'parent')


def test_ambiguity_preserved_on_all_arms():
    ties = read(ROOT/'ties.json')
    expected = {}
    for k in read(ROOT/'pins.json'):
        for uid, row in read(ROOT/(k+'.json'))['rows'].items():
            for arm, verdict in row.get('arms', {}).items():
                if verdict.get('status') == 'AMBIGUOUS':
                    assert not verdict['passed'] and verdict['selected'] is None
                    valid = [t for t in verdict['trials'] if t['status']=='PASS']
                    size = min(t['lines'] for t in valid)
                    expected[k,uid,arm] = [t['hash'] for t in valid if t['lines']==size]
    assert len(ties) == len(expected)
    assert expected == {(t['group'], t['id'], t['arm']):t['candidates'] for t in ties}


@pytest.mark.parametrize('shape,relation,status', [
    ('[3:0]', '< ((5) + 1)', 'SAME_TABLE'),
    ('[3:0]', '< 5', 'DISTINCT'),
    ('signed [3:0]', '< 6', 'UNSUPPORTED'),
    ('[15:0]', '< 6', 'UNSUPPORTED'),
    ('[3:0]', '< 4\'d6', 'UNSUPPORTED'),
    ('[3:0]', '< 3 + 2 + 1', 'UNSUPPORTED'),
])
def test_guard_domain(tmp_path, shape, relation, status):
    folder = tmp_path/'original'
    folder.mkdir()
    (folder/'case.json').write_text(json.dumps(dict(files=['m.sv'], top='unit', observe='y', expected=[0])))
    (folder/'bench.sv').write_text('module tb; unit x(); endmodule')
    original = 'if (idx == 4) begin'
    (folder/'m.sv').write_text(f'module unit(input {shape} idx, output reg y);\nalways @* begin\n'
                               f'{original}\n y = 1; end else y = 0; end\nendmodule\n')
    candidates = []
    for i, test in enumerate(('<= 5', relation)):
        edits = [dict(before=original, after=f'if (idx {test}) begin', file='m.sv', line=3)]
        dst = tmp_path/str(i)
        shutil.copytree(folder, dst)
        tree = apply_answer(dst, dict(root_cause='test', edits=edits))
        candidates.append(dict(tree=tree, edits=edits))
    proof = compare_guards(folder, candidates)
    assert proof['status'] == status
    if status == 'SAME_TABLE':
        assert proof['known_inputs'] == 16
