"""Evaluator-only regression tests. Do not run the repair loop in this audit."""
import ast

import pytest

from tools.v19.inventory import WORKER, coverage, summarize


def proposal(line, text):
    return dict(edits=[dict(file='f', line=line, after=text)])


def sample():
    a, b, c = proposal(1,' a '), proposal(1,'b'), proposal(2,'c')
    channels = dict(bounds=[a,b],parameters=[],geometry=[a],blocks=[c],qualifiers=[])
    replay = dict(inputs={}, channels=channels, kept=dict(blocks=[a,c],symbolic=[a]))
    original = dict(inputs={}, generation={k:len(v) for k,v in channels.items()},
                    results={'x':proposal(1,'a'),'y':proposal(1,'other')},
                    decisions=dict(blocks=dict(attempts=['x']),symbolic=dict(attempts=['y'])))
    return replay, original


def test_stage_identity_ignores_whitespace_but_not_replacement_text():
    result = summarize(*sample(), {('f',1),('f',2)}, False)
    full, partial = (result['arms'][k] for k in ('blocks','symbolic'))
    assert full['generated']['count'] == 3
    assert full['filtered']['count'] == 1
    assert full['eligible']['touched_union'] == 2
    assert full['eligible']['most_together'] == 1
    assert not full['eligible']['complete']
    assert full['tried']['count'] == full['untried']['count'] == 1
    assert partial['tried']['count'] == 0 and partial['untried']['count'] == 1


@pytest.mark.parametrize('key', ['inputs','generation'])
def test_drift_stops_diagnostic(key):
    replay, stored = sample()
    stored[key]['new'] = 1
    with pytest.raises(ValueError, match='generation drift'):
        summarize(replay, stored, set(), False)


def test_filtered_set_must_be_generated_by_that_arm():
    replay, stored = sample()
    replay['kept']['symbolic'].append(proposal(2,'c'))
    with pytest.raises(ValueError, match='pool drift'):
        summarize(replay,stored,set(),True)


def test_no_full_coverage_claim_for_insertions():
    assert coverage({(('f',1,'x'),)}, {('f',1)}, True)['complete'] is None
    assert coverage(set(),set(),False)['complete'] is None


def test_worker_has_one_observation_and_no_trial_or_select_calls():
    calls = [node.func.id for node in ast.walk(ast.parse(WORKER))
             if isinstance(node,ast.Call) and isinstance(node.func,ast.Name)]
    assert calls.count('record') == 1
    assert 'alternate' in calls and 'new_candidates' in calls
    assert not set(calls) & {'run','choose','trial','test_extra','verify','evaluate'}
