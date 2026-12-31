"""Pure checks of frozen search accounting, fallback and profile scope."""
from contextvars import copy_context
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v110 import search
from tools.v110.compat import ALLOW_FORWARD_REFERENCES, OBS_DESCRIPTOR, profile, separated
from tools.v19 import search as legacy


@pytest.fixture
def synthetic_search(monkeypatch):
    def edit(line):
        return dict(file='unit.sv', line=line, before='before', after='after')

    old = [dict(kind='old', edit=edit(n)) for n in range(1, 193)]
    channels = {
        'parameters': [],
        'bounds': [],
        'geometry': [],
        'blocks': [dict(kind='block', edits=[edit(n)]) for n in range(300, 340)],
        'qualifiers': [],
    }
    extras = {
        'state': [dict(kind='phase-hold', edits=[edit(n)]) for n in range(400, 420)],
        'events': [dict(kind='event-next', edits=[edit(n)]) for n in range(500, 520)],
        'capture': [dict(kind='capture-held', edits=[edit(600)])],
    }
    simulated = []

    class Proxy:
        def __init__(self, *_):
            self.status = 'MATCHED'
            self.count = self.invalid = self.baselines = 0

        def score(self, rows):
            self.count += 1
            return 1

    def trial(folder, rows, expected, width):
        simulated.append(tuple(row['edit']['line'] for row in rows))
        passed = simulated[-1] == (600,)
        return dict(status='PASS' if passed else 'FAIL', simulations=1), 0 if passed else 1

    seal = {'unit.sv': 'fixed'}
    for engine in (search, legacy):
        for name, stub in {
            'packet': lambda _: seal,
            'read': lambda _: {'expected': [0]},
            'links': lambda *_: SimpleNamespace(ranks={}, relation=lambda *_: 0),
            'portfolios': lambda *_: (old, []),
            'expansions': lambda *_: [],
            'alternate': lambda *_: (channels, {}),
            'Estimates': Proxy,
            'trial': trial,
        }.items():
            monkeypatch.setattr(engine, name, stub)
    for module in (search.generate, search.routing):
        monkeypatch.setattr(module, 'proposals', lambda *_: [])
    for name, rows in extras.items():
        monkeypatch.setattr(getattr(search, name), 'proposals', lambda *_, rows=rows: rows)
    return Path('/unused'), dict(inputs=seal, values=[3], width=2), simulated


def test_dense_search_enforces_local_caps_and_keeps_comparison_isolated(synthetic_search):
    folder, trace, simulated = synthetic_search
    comparison = search.run(folder, trace, compare=True)
    decisions = comparison['decisions']
    for row in decisions.values():
        assert len(row['attempts']) == len(set(row['attempts'])) == 24
        assert row['proxy_pairs'] <= 64
    assert comparison['proxy']['single'] == 192
    assert decisions['v19']['proxy_pairs'] == 64
    assert comparison['simulations'] == len(simulated) + 1
    assert len(simulated) == len(set(simulated)) == len(comparison['results'])
    assert len(simulated) < sum(len(row['attempts']) for row in decisions.values())
    assert decisions['v19']['status'] == decisions['state']['status'] == 'UNKNOWN'
    selected = decisions['temporal']['selected']
    assert selected and decisions['temporal']['kinds'][selected] == 'capture-held'
    assert all(selected not in decisions[arm]['attempts'] for arm in ('v19', 'state'))
    assert search.run(folder, trace)['decisions']['temporal'] == decisions['temporal']
    assert legacy.run(folder, trace)['decisions']['blocks'] == decisions['v19']


@pytest.mark.parametrize(
    ('channel', 'affected'), [
        ('state', {'state', 'temporal'}),
        ('events', {'state', 'temporal'}),
        ('capture', {'temporal'}),
    ],
)
def test_generator_failure_preserves_only_eligible_arms(monkeypatch, synthetic_search,
                                                        channel, affected):
    folder, trace, _ = synthetic_search

    def fail(*_):
        raise ValueError('synthetic generator failure')

    monkeypatch.setattr(getattr(search, channel), 'proposals', fail)
    comparison = search.run(folder, trace, compare=True)
    assert comparison['problems'] == {channel: 'ValueError'}
    assert {arm for arm, row in comparison['decisions'].items() if 'error' in row} == affected
    for arm, row in comparison['decisions'].items():
        if arm in affected:
            assert row == {'error': 'ValueError'}
        else:
            assert len(row['attempts']) == 24
    with pytest.raises(ValueError, match='synthetic generator failure'):
        search.run(folder, trace)


def test_failed_shared_generation_means_no_arm_has_a_trial(monkeypatch, synthetic_search):
    folder, trace, simulated = synthetic_search

    def fail(*_):
        raise RuntimeError('synthetic shared failure')

    monkeypatch.setattr(search, 'alternate', fail)
    comparison = search.run(folder, trace, compare=True)
    assert comparison['decisions'] == dict.fromkeys(search.ARMS, {'error': 'RuntimeError'})
    assert comparison['results'] == {} and not simulated
    assert comparison['simulations'] == 1


def test_profile_is_context_local_and_restores_after_nested_exception():
    def settings():
        return ALLOW_FORWARD_REFERENCES.get(), OBS_DESCRIPTOR.get()

    initial = settings()
    with profile('forward'):
        assert settings() == (True, None)
        outer = copy_context()
        with pytest.raises(RuntimeError, match='synthetic unwind'):
            with profile('separate'):
                assert settings() == (False, separated)
                assert outer.run(settings) == (True, None)
                with profile('strict'):
                    assert settings() == (False, None)
                assert settings() == (False, separated)
                raise RuntimeError('synthetic unwind')
        assert settings() == (True, None)
    assert settings() == initial
