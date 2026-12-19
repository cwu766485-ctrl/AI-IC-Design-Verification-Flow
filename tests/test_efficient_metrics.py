"""Synthetic C/D receipts, with no model, simulator, or design access."""
import json

import pytest

from runtime.phase17 import sha
from tools.efficient.metrics import UNKNOWN, compare


def write(path, value):
    path.write_text(json.dumps(value))
    return path


def campaign(root, *, failed=False, incomplete=False, reviewed=False):
    root.mkdir()
    attempts = []
    for arm in ("C", "D"):
        if incomplete and arm == "D":
            attempts.append({"task": "task01", "arm": arm, "status": "LAUNCH_REQUESTED"})
            continue
        d = arm == "D"
        private = root / "task01-r1" / ("private-" + arm.lower())
        private.mkdir(parents=True)
        profile = write(private / "profile.json", {"totals_observed": {"output_bytes": 130 if d else 180},
                         "unknown_output_tools": 1, "tools": [{"secret": "DO_NOT_EXPORT"}]})
        row = {
            "arm": arm, "status": "BLOCKED" if d and failed else "PASS",
            "repair_status": "BUDGET_EXCEEDED" if d and failed else "PATCH_SUBMITTED",
            "submitted_status": "PATCH_SUBMITTED", "artifact_integrity": "PASS",
            "stages": [{"status": "PASS"}], "isolation": {"status": "PASS"},
            "model_attempted": True, "session_id": root.name + arm + "DO_NOT_EXPORT",
            "input_tokens": 60 if d else 100, "cached_input_tokens": 30 if d else 60,
            "output_tokens": 7, "tool_calls": 7 if d else 10, "eda_runtime_seconds": 3.25,
            "end_to_end_wall_seconds": 80.0 if d else 100.0, "returned_hashes": {"candidate.diff": "patch"},
            "profile.json_sha256": sha(profile), "private_notes": "DO_NOT_EXPORT",
        }
        write(private / "experiment.json", row)
        if reviewed and d:
            result = write(private / "evaluation.json", {
                "status": "PASS", "validation_sha256": "validation",
                "screen": {"candidate_diff_sha256": "patch"}, "notes": "DO_NOT_EXPORT"})
            write(private / "repair-review.json", {
                "arm": arm, "decision": "PASS", "evaluation_sha256": sha(result),
                "candidate_diff_sha256": "patch", "validation_sha256": "validation",
                "reviewer": "DO_NOT_EXPORT"})
        attempts.append({"task": "task01", "arm": arm, "actual_tokens": row["input_tokens"] + 7})
    write(root / "campaign-summary.json", {"attempts": attempts, "stop_reason": "DO_NOT_EXPORT"})
    return root


def test_separate_research_targets_from_gate_and_verification(tmp_path):
    old = campaign(tmp_path / "before", failed=True)
    new = campaign(tmp_path / "after", reviewed=True)
    result = compare(old, new)
    assert "DO_NOT_EXPORT" not in json.dumps(result)
    old_pair = result["old"]["pairs"][0]
    assert old_pair["trial_gate"] == "FAIL" and old_pair["efficiency_only"] == "PASS"
    assert result["new"]["pairs"][0]["trial_gate"] == "PASS"
    assert len(result["new_vs_old_matched"]) == 2
    assert result["old"]["per_arm"]["D"]["totals"]["total_tokens"] == 67
    assert result["old"]["per_arm"]["D"]["cost_per_confirmed_repair"]["total_tokens"] == UNKNOWN
    assert result["new"]["per_arm"]["D"]["cost_per_qualified_confirmed_repair"]["total_tokens"] == 67
    totals = result["new"]["all_attempts"]
    assert totals["cost_per_confirmed_repair"]["total_tokens"] == 174
    assert totals["totals"]["observed_output_bytes"] == 310
    assert totals["totals"]["uncached_input_tokens"] == 70
    assert totals["totals"]["eda_runtime_seconds"] == 6.5
    assert totals["verification_missing"] == 1


def test_incomplete_pair_keeps_known_spend(tmp_path):
    result = compare(campaign(tmp_path / "old"), campaign(tmp_path / "new", incomplete=True))["new"]
    assert result["all_attempts"]["attempts"] == 2
    assert result["all_attempts"]["totals"]["total_tokens"] == UNKNOWN
    assert result["all_attempts"]["known_total_tokens"] == 107
    assert result["pairs"][0]["trial_gate"] == "NOT_RUN"


def test_qualification_sensitivity_and_review_binding(tmp_path):
    old = campaign(tmp_path / "old")
    new = campaign(tmp_path / "new", failed=True, reviewed=True)
    stats = compare(old, new)["new"]["per_arm"]["D"]
    assert stats["cost_per_confirmed_repair"]["total_tokens"] == 67
    assert stats["cost_per_qualified_confirmed_repair"]["total_tokens"] == UNKNOWN
    write(new / "task01-r1/private-d/evaluation.json", {"status": "PASS"})
    with pytest.raises(ValueError, match="review"):
        compare(old, new)


def test_unknown_cached_and_no_implicit_review(tmp_path):
    old = campaign(tmp_path / "old")
    new = campaign(tmp_path / "new", reviewed=True)
    private = new / "task01-r1/private-d"
    (private / "repair-review.json").unlink()
    path = private / "experiment.json"
    row = json.loads(path.read_text())
    row["cached_input_tokens"] = UNKNOWN
    write(path, row)
    stats = compare(old, new)["new"]
    assert stats["pairs"][0]["trial_gate"] == "FAIL"
    assert stats["pairs"][0]["targets"]["uncached_input_tokens"] == UNKNOWN
    assert stats["per_arm"]["D"]["verified"] == 0
    assert stats["rows"][1]["regression"] == "PASS"


def test_reused_session_or_profile_drift_rejected(tmp_path):
    old = campaign(tmp_path / "old")
    with pytest.raises(ValueError, match="reused"):
        compare(old, old)
    new = campaign(tmp_path / "new")
    write(new / "task01-r1/private-c/profile.json", {})
    with pytest.raises(ValueError, match="profile"):
        compare(old, new)
