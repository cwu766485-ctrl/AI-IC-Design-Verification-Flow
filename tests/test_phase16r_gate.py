"""Synthetic seals only. No campaign, development labels, or design data."""

from copy import deepcopy
import json

import pytest

from runtime.phase16f import canonical_sha, code_hashes
from runtime.phase17 import make_plan, offline_gate, sha, verify_phase16r_task


def write(path, value):
    path.write_text(json.dumps(value))
    return path


@pytest.fixture
def artifacts(tmp_path):
    from runtime.phase16r import POLICY, BASELINE_SHA

    generation = tmp_path / "generation"
    generation.mkdir()
    names = [f"task{i:02}" for i in range(1, 7)]
    config = write(tmp_path / "config.json", {})
    tasks = [
        {
            "split": "development",
            "challenge_id": name,
            "hardware_config": str(config),
            "hardware_config_sha256": sha(config),
            "packet_sha256": canonical_sha(name),
        }
        for name in names
    ]
    catalog = write(
        tmp_path / "catalog.json",
        tasks + [{"challenge_id": f"unseen{i}", "split": "heldout"} for i in range(9)],
    )
    history = write(
        tmp_path / "history.json",
        {"rows": [{"challenge_id": name, "input_tokens": 100, "output_tokens": 50} for name in names]},
    )
    phase9 = write(tmp_path / "history9.json", {"rows": []})
    ranking = [{"path": "fixture.sv", "start_line": i, "end_line": i, "rank": i} for i in range(1, 7)]
    packet = {
        "candidate_limit": 200,
        "queries": [
            {
                "bytes": budget,
                "reply_sha256": canonical_sha(i),
                "state_sha256": canonical_sha([i]),
                "citation_failures": 0,
                "citation_checks": 1,
            }
            for i, budget in enumerate((12000, 16000, 16000))
        ],
    }
    rows = []
    raw = {}
    for task in tasks:
        name = task["challenge_id"]
        common = {
            "task": name,
            "analysis_config_sha256": canonical_sha(POLICY),
            "hardware_config_sha256": sha(config),
            "packet_sha256": task["packet_sha256"],
            "compression": {"compression_ratio": 0.95},
        }
        raw[name] = {
            **common,
            "policy": POLICY,
            "rankings": {"R5": ranking, "R12": deepcopy(ranking)},
            "packets": {"R12/E5": deepcopy(packet), "independent/R12/E5": deepcopy(packet)},
        }
        write(generation / f"{name}.json", raw[name])
        first = 1 if len(rows) < 4 else 6
        metrics = {"candidate_pool_size": 6, "relevant_rtl_recall": 0.7}
        rows.append(
            {
                **common,
                "methods": {
                    "R5": {**metrics, "first_rank": 6, "reciprocal_rank": 1 / 6, "top_5": False},
                    "R12": {
                        **metrics,
                        "first_rank": first,
                        "reciprocal_rank": 1 / first,
                        "top_5": first <= 5,
                    },
                },
                "citation_failures": 0,
            }
        )
    seal = {
        "commit": "a" * 40,
        "baseline_freeze_sha256": BASELINE_SHA,
        "tasks": names,
        "policy": POLICY,
        "code_hashes": code_hashes(),
        "catalog_sha256": sha(catalog),
        "sha256": {p.name: sha(p) for p in generation.glob("*.json")},
    }
    generation_path = write(generation / "generation-freeze.json", seal)
    summary = {
        "schema": "phase16R",
        "candidate_policy": POLICY,
        "generation_dir": str(generation),
        "generation_freeze_sha256": sha(generation_path),
        "tasks": rows,
        "heldout_evaluated": 0,
        "new_model_sessions": 0,
    }
    summary["gate"] = offline_gate(summary)

    def plan():
        offline = write(tmp_path / "summary.json", summary)
        write(tmp_path / "freeze.json", {"commit": seal["commit"], "sha256": {offline.name: sha(offline)}})
        return make_plan(catalog, history, offline, phase9)

    return summary, seal, generation_path, tasks[0], raw[names[0]], plan


def test_registered_r12_only_yields_a_plan(artifacts):
    summary, seal, _, _, _, plan = artifacts
    result = plan()
    assert result["eligible"] and result["plan_only"]
    assert result["ranking_mode"] == "R12" and result["evidence_mode"] == "E5"
    assert not result["original_R5_gate"]["top5"]
    assert result["approved_tokens"] == result["actual_model_sessions"] == 0
    assert result["analysis_code_sha256"] == seal["code_hashes"]
    assert all(s["status"] == "WAITING_BUDGET_APPROVAL" for s in result["stages"])
    summary["tasks"][0]["methods"]["R12"].update(first_rank=6, reciprocal_rank=1 / 6, top_5=False)
    summary["gate"] = offline_gate(summary)
    assert all(s["status"] == "BLOCKED_OFFLINE_GATE" for s in plan()["stages"])


def test_r12_downgrade_and_code_drift_rejected(artifacts):
    summary, seal, path, _, _, plan = artifacts
    del summary["schema"]
    with pytest.raises(ValueError, match="unknown offline schema"):
        plan()
    summary["schema"] = "phase16R"
    seal["code_hashes"].pop("runtime/phase17.py")
    summary["generation_freeze_sha256"] = sha(write(path, seal))
    with pytest.raises(ValueError, match="implementation differs"):
        plan()


def test_r12_policy_and_ranking_tamper_rejected(artifacts):
    summary, _, path, _, raw, plan = artifacts
    policy = summary["candidate_policy"]
    summary["candidate_policy"] = {**policy, "evidence_mode": "E1"}
    with pytest.raises(ValueError, match="policy differs"):
        plan()
    summary["candidate_policy"] = policy
    raw["rankings"]["R12"].reverse()
    write(path.parent / "task01.json", raw)
    with pytest.raises(ValueError, match="digest mismatch"):
        plan()


@pytest.mark.parametrize("fault", ["over_budget", "replay", "limit", "rank", "citation", "recall"])
def test_r12_even_consistently_resealed_artifacts_must_match_runtime(artifacts, fault):
    summary, _, _, task, raw, _ = artifacts
    row = summary["tasks"][0]
    if fault == "over_budget":
        for packet in raw["packets"].values():
            packet["queries"][1]["bytes"] += 1
    elif fault == "replay":
        raw["packets"]["independent/R12/E5"]["queries"][0]["state_sha256"] = canonical_sha("other")
    elif fault == "limit":
        raw["packets"]["R12/E5"]["candidate_limit"] += 1
    elif fault == "rank":
        raw["rankings"]["R12"][0]["rank"] = 0
    elif fault == "citation":
        row["citation_failures"] = 1
    else:
        row["methods"]["R12"]["relevant_rtl_recall"] = 1.0
    with pytest.raises(ValueError, match="phase16R"):
        verify_phase16r_task(task, raw, row, summary["candidate_policy"])


def test_removed_schema_and_wrong_parent(artifacts):
    summary, seal, path, _, _, plan = artifacts
    seal["baseline_freeze_sha256"] = "0" * 64
    summary["generation_freeze_sha256"] = sha(write(path, seal))
    with pytest.raises(ValueError, match="separate offline seals"):
        plan()
    for k in ("schema", "candidate_policy", "generation_freeze_sha256", "generation_dir"):
        summary.pop(k)
    with pytest.raises(ValueError, match="unknown offline schema"):
        plan()
