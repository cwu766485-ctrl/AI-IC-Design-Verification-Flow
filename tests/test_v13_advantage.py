"""Synthetic arithmetic only. These fixtures are never evidence of model usage."""
import json
from pathlib import Path

import pytest

from tools.v13.advantage import assess, plan, STAGES


def samples(stage="25.2"):
    def fixture(i, task, arm):
        native = arm == "A"
        return dict(fixture=True, stage=stage, arm=arm, task=task, packet_sha256=task,
                    session_id=f"fixture-{arm}-{i}", model_identifier="gpt-6.2-sol",
                    reasoning_effort="medium", early_stopped=False, model_attempted=True,
                    input_tokens=480000 if native else 288000, output_tokens=20000,
                    cached_input_tokens=160000 if native else 48000, simulation_count=2,
                    end_to_end_wall_seconds=600 if native else 480, tool_calls=50 if native else 35,
                    status="PASS", independent_execution="PASS", isolation={"status": "PASS"},
                    artifact_integrity="PASS", citation="PASS", review="PASS",
                    independent_regression="PASS", submitted_status="PATCH_SUBMITTED",
                    repair_status="PATCH_SUBMITTED", stages=[{"status": "PASS"}],
                    candidate_sha256="fixture", validated_sha256="fixture")
    return [[fixture(i, task, arm) for arm in "AD"] for i, task in enumerate(STAGES[stage])]


def test_plan_is_closed():
    p = plan()
    assert p == json.loads((Path(__file__).resolve().parents[1]/"configs/v1.3/advantage.json").read_text())
    assert p["sessions_authorized"] == p["approved_tokens"] == p["heldout_opened"] == p["actual_sessions"] == 0
    assert p["plan_only"] and not p["launch_available"]
    assert assess()["status"] == "NOT_RUN" and assess()["synthetic"] is None


@pytest.mark.parametrize("stage", list(STAGES))
def test_exact_minimum_still_not_real(stage):
    out = assess(samples(stage), stage=stage)
    assert out["status"] == "NOT_RUN" and not out["advantage_demonstrated"]
    assert out["synthetic"]["thresholds_met"]
    assert out["synthetic"]["reductions"] == dict(input_tokens=.4, uncached_input_tokens=.25,
                                                   tool_calls=.3, end_to_end_wall_seconds=.2)
    assert out["synthetic"]["by_arm"]["A"]["per_repair"]["total_tokens"] == 500000
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("arm,change", [
    (0, {"output_tokens": 20001}), (0, {"tool_calls": 51}), (0, {"simulation_count": 3}),
    (0, {"end_to_end_wall_seconds": 600.01}), (0, {"cached_input_tokens": 480000}),
    (1, {"review": "FAIL"}), (1, {"independent_regression": "NOT_RUN"}), (1, {"stages": []}),
    (1, {"validated_sha256": "other"}), (1, {"citation": "UNKNOWN"}), (1, {"early_stopped": True}),
    (1, {"model_identifier": "different"}), (1, {"input_tokens": 288001}),
])
def test_no_expansion_after_failed_pair(arm, change):
    pairs = samples()
    pairs[0][arm].update(change)
    result = assess(pairs)["synthetic"]
    assert not result["thresholds_met"] and result["continued_after_failure"]
    assert result["by_arm"]["A"]["attempts"] == 3


@pytest.mark.parametrize("change", [
    {"fixture": False}, {"fixture": 1}, {"session_id": "fixture-D-0"}, {"arm": "C"},
    {"packet_sha256": "other"}, {"task": "task06"}, {"stage": "26.1"},
    {"input_tokens": True}, {"cached_input_tokens": 288001}, {"end_to_end_wall_seconds": float("nan")},
])
def test_reject_invalid_evidence(change):
    pairs = samples()
    pairs[1][1].update(change)
    with pytest.raises(ValueError):
        assess(pairs)


def test_no_cherry_picking_or_zero_denominator():
    pairs = samples()
    assert not assess(pairs[:1])["synthetic"]["thresholds_met"]
    for pair in pairs:
        for row in pair:
            row.update(review="FAIL", tool_calls=0)
    result = assess(pairs)["synthetic"]
    assert not result["thresholds_met"] and result["reductions"]["tool_calls"] is None
    assert result["by_arm"]["A"]["per_repair"]["total_tokens"] is None


def test_ratio_uses_all_attempts_not_mean_of_pair_percentages():
    pairs = samples()
    pairs[0][0].update(input_tokens=10000, cached_input_tokens=0)
    pairs[0][1].update(input_tokens=7000, cached_input_tokens=0)
    out = assess(pairs)["synthetic"]
    assert all(out["pairs_passed"]) and not out["thresholds_met"]
    assert out["reductions"]["input_tokens"] == pytest.approx(1 - 583000 / 970000)
