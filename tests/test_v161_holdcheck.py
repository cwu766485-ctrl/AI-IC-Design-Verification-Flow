from hashlib import sha256
import pytest
from tools.v14r2.spectrum import encoded
from tools.v161 import holdcheck
from tests.test_v161_assist import packet_for


def test_secondary_observations_are_checked_without_changing_original(tmp_path, monkeypatch):
    source = packet_for(tmp_path / 'orig')
    fixture = packet_for(tmp_path / 'other')
    before = holdcheck.identity(source)
    monkeypatch.setattr(holdcheck, 'measure', lambda path: ([2,3,4,6],4))
    got = holdcheck.run_case(source, fixture)
    assert got == dict(width=4, checked=4, failures=1,
                       outcomes=sha256(encoded([2,3,4,6])).hexdigest())
    assert before == holdcheck.identity(source)


def test_secondary_does_not_replace_dut(tmp_path):
    source = packet_for(tmp_path / 'orig')
    fixture = packet_for(tmp_path / 'other')
    manifest = fixture / 'case.json'
    manifest.write_text(manifest.read_text().replace('test','otherdesign'))
    with pytest.raises(ValueError, match='design mismatch'):
        holdcheck.run_case(source, fixture)


def test_secondary_stimulus_manifest(tmp_path):
    from tools.v161 import robust
    from tools.v14r2.isolation import read

    result = robust.generate(tmp_path / 'new')
    assert result == robust.PINS
    assert sha256(encoded(result)).hexdigest() == '7056f2fbcdfc8362c71a8ccb66fddf2addf2921d45ecb0924043b1b0f5d4b395'
    for index, size in zip('124', [1152, 450, 80], strict=True):
        assert len(read(tmp_path / 'new' / index / 'case.json')['expected']) == size


def test_trial_controls_never_invoke_search(monkeypatch):
    from tools.v161 import trial
    monkeypatch.setattr(trial, 'brief', lambda *_: 'new')
    monkeypatch.setattr(trial, 'render', lambda *_: 'old')
    assert trial.evidence(None, None, None, 'G') == 'new'
    assert trial.evidence(None, None, None, 'B') == 'old'
    with pytest.raises(ValueError):
        trial.evidence(None, None, None, 'A')
    assert list(trial.ORDER.values()) == ['ABG', 'BGA', 'GAB']


def test_frozen_triads_and_extra_results_join_by_case_and_arm():
    from tools.v161 import score, robust
    from tools.v14r2.isolation import digest, read

    trial = score.DOC / 'trial'
    for name, pin in read(trial / 'seal.json').items():
        assert digest(trial / name) == pin
    main = read(trial / 'comparison.json')
    assert main == score.summarize(main['rows'], score.controls(trial))
    assert (trial / 'sessions.csv').read_bytes() == score.table(main['rows'])
    third = read(trial / 'holdcheck.json')
    timing = read(trial / 'timing.json')
    assert timing['seal'] == third['trial_seal'] == main['seal'] == score.PIN
    assert third['additional_seal'] == sha256(encoded(robust.PINS)).hexdigest()
    assert {i + '/' + f:h for i,v in third['fixtures'].items() for f,h in v.items()} == robust.PINS
    assert set(timing['rows']) == set(score.NAMES)
    counts = dict.fromkeys(score.ARMS, 0)
    for row in main['rows']:
        i, a = row['case'], row['arm']
        assert timing['rows'][i+a]['timeline']['validated'] == row['seconds']
        entry = third['results'][i]
        assert entry['controls']['original']['failures'] > 0
        arm = entry['arms'][a]
        assert arm['primary'] == row['passed']
        assert holdcheck.validation(arm['result'], entry['controls']['reference'])['passed'] == arm['passed']
        counts[a] += int(arm['primary'] and arm['passed'])
    assert counts == third['both']
