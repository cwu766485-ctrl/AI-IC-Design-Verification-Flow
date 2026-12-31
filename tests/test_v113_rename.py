"""Synthetic rename and decision checks for the source-free topology audit."""
import json

import pytest

from tools.v113 import rename_audit as review


def test_renaming_preserves_nonidentifiers_and_rejects_collisions():
    original = "module legacy(input wire tick); assign legacy = tick; endmodule\n"
    renamed = "module n101010(input wire n202020); assign n101010 = n202020; endmodule\n"
    aliases = review.renaming(original, renamed)
    assert aliases == {'legacy': 'n101010', 'tick': 'n202020'}
    assert review.normalized(original, aliases) == renamed
    with pytest.raises(ValueError, match='one-to-one'):
        review.renaming(original, renamed.replace('n202020', 'n101010'))
    with pytest.raises(ValueError, match='non-identifier change'):
        review.renaming(original, renamed.replace('= n202020', '= ~n202020'))


def test_stimulus_retains_order_width_and_value():
    bench = "    vector_rom[0] = 8'ha;\n    vector_rom[1] = 8'h07;\n"
    assert review.stimulus(bench) == [(8, 10), (8, 7)]
    with pytest.raises(ValueError, match='index or width'):
        review.stimulus(bench.replace('[1]', '[0]'))


def worker(filename, module, width_drift=False):
    source = f"module {module};\nassign {module} = 0;\nendmodule\n"
    edits = [dict(file=filename, line=2, before=f'assign {module} = 0;',
                  after=f'assign {module} = 1;')]
    h = review.signature(edits)
    return source, dict(decisions={key: dict(attempts=[h], status='UNIQUE', selected=h)
                                   for key in review.ARMS},
                        results={h: dict(edits=edits, status='FAIL' if width_drift else 'PASS',
                                         wrong_bits=1 if width_drift else 0, simulations=1)})


def test_equal_candidate_can_have_different_measurement():
    src_a, a = worker('legacy.sv', 'legacy')
    src_b, b = worker('n123abc.sv', 'n123abc', width_drift=True)
    pools = [review.candidate_rows(a, 'legacy.sv', src_a, {'legacy': 'n123abc'}, 'n123abc.sv'),
             review.candidate_rows(b, 'n123abc.sv', src_b, {}, 'n123abc.sv')]
    result = review.compare_arm('D192', [a, b], pools)
    assert result['same_order'] and result['common_edits'] == 1
    assert result['common_equal_status'] == result['common_equal_wrong_bits'] == 0
    assert result['first_difference']['position'] == 1
    assert result['first_difference']['attempts'] == [next(iter(pool)) for pool in pools]
    assert 'assign' not in json.dumps(result)


def test_unbound_candidate_edit_is_rejected():
    source, row = worker('legacy.sv', 'legacy')
    next(iter(row['results'].values()))['edits'][0]['line'] = 1
    with pytest.raises(ValueError, match='unbound candidate'):
        review.candidate_rows(row, 'legacy.sv', source, {}, 'legacy.sv')


def test_reordered_candidates_are_detected_separately_from_results():
    rows = [{'decisions': {'A24': dict(attempts=seq, status='UNKNOWN', selected=None)}}
            for seq in (['a', 'b'], ['d', 'c'])]
    outcomes = ('FAIL', 1, 1, 'measured')
    pools = [dict(a=('first', outcomes), b=('second', outcomes)),
             dict(c=('first', outcomes), d=('second', outcomes))]
    result = review.compare_arm('A24', rows, pools)
    assert not result['same_order'] and result['positional_edit_matches'] == 0
    assert result['common_equal_trial'] == 2
    assert result['first_difference']['attempts'] == ['a', 'd']


def test_audit_binds_roster_data_and_sealed_decisions(tmp_path, monkeypatch):
    doc, fixture = tmp_path / 'docs', tmp_path / 'fixtures'
    doc.mkdir()
    fixture.mkdir()
    monkeypatch.setattr(review, 'DOC', doc)
    monkeypatch.setattr(review, 'FIXTURES', fixture)
    data, run = tmp_path / 'data/topology', tmp_path / 'run/topology'
    files, decisions, projects = {}, {}, {}

    def put(root, name, blob):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = blob.encode() if isinstance(blob, str) else json.dumps(blob).encode()
        path.write_bytes(payload)
        return review.digest(payload)

    for index in range(18):
        uid = f'{index:016x}'
        named = index % 2 == 0
        module = 'legacy' if named else f'n{index:06x}'
        filename = module + '.sv'
        code, row = worker(filename, module)
        projects[uid] = dict(repo=f'pair-{index // 2}/rtl', kind='synthetic',
                             variant='named' if named else 'anonymous')
        src_file = f'{uid}/public/{filename}'
        files[src_file] = put(data, src_file, code)
        for vector, split in enumerate(review.SPLITS):
            paths = {root: f'{uid}/{split}/{root}' for root in ('bench.sv', 'case.json')}
            files[paths['bench.sv']] = put(data, paths['bench.sv'],
                                          f"{module} dut();\nvector_rom[0] = 4'h{vector};\n")
            files[paths['case.json']] = put(data, paths['case.json'],
                                           dict(top=module, observe=module, outputs=[module],
                                                files=[filename], headers=[], expected=[0]))
        row['inputs'] = {name: files[f'{uid}/public/{name}'] for name in (filename, 'case.json', 'bench.sv')}
        decisions[uid] = put(run, uid + '.json', row)
    files['ids.json'] = put(data, 'ids.json', list(projects))
    files['export/projects.json'] = put(data, 'export/projects.json', projects)
    put(fixture, 'freeze.json', dict(cases=18, files=files))
    preflight = put(doc, 'topology-preflight.json', dict(files=files, projects=projects))
    seal = dict(preflight=preflight, decisions=decisions)
    put(doc, 'topology-seal.json', seal)
    put(run, 'seal.json', seal)

    result = review.audit(tmp_path)
    assert len(result['pairs']) == 9
    assert result['counts']['D192'] == dict(comparable=9, same_order=9, same_measurements=9)
    assert 'assign' not in json.dumps(result)
    put(run, '0000000000000000.json', {})
    with pytest.raises(ValueError, match='sealed decision drift'):
        review.audit(tmp_path)
