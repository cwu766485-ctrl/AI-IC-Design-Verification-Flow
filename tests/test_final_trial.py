"""Model-free integration tests of the approval boundary and fail-stop pair scheduler."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from tools.efficient import launch as original
from tools.final_trial import launch, trial
from tools.final_trial.preflight import source


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


@pytest.fixture
def data(tmp_path):
    root = tmp_path / "run"
    probe = put(tmp_path / "probe", {"source": source()})
    stages = [{"id": stage, "split": "development", "tasks": list(trial.previous.RESERVES),
               "planned_attempts": 6, "arms": list(stage)} for stage in ("CD", "AD")]
    approval = put(tmp_path / "approval.json", {
        "authorization": "APPROVED", "protocol": trial.PROTOCOL, "registration": trial.REGISTRATION,
        "commit": "test", "root": str(root), "scope": "CD", "max_attempts": 6,
        "soft_total_tokens": 9489284, "stop_on_failed_pair": True, "preflight_sha256": sha(probe)})
    return root, {"stages": stages}, approval, probe, "test"


def test_scope_and_total(data):
    stage, grant, sessions = trial.authorized_stage(*data, "CD")
    assert stage["arms"] == ["C", "D"] and not sessions
    assert grant["soft_total_tokens"] == 2 * sum(grant["reserves"].values()) == 9489284
    assert grant["campaign"] == str(data[0] / "CD")
    with pytest.raises(ValueError, match="scope"):
        trial.authorized_stage(*data, "AD")


@pytest.mark.parametrize("field,changed", [
    ("stop_on_failed_pair", False), ("commit", "forged"), ("authorization", "WAITING"),
    ("max_attempts", 7), ("soft_total_tokens", 9489285), ("protocol", "phase17-efficiency-01"),
    ("root", "another"), ("preflight_sha256", "changed"), ("scope", "all")])
def test_reject_different_or_retired_approval(data, field, changed):
    path = data[2]
    put(path, {**read(path), field: changed})
    with pytest.raises(ValueError):
        trial.authorized_stage(*data, "CD")


@pytest.mark.parametrize("outcome", ["FAIL", "INELIGIBLE", "PARTIAL", "NOT_RUN", "PASS"])
def test_follow_on_requires_verified_previous(data, monkeypatch, outcome):
    root, _, path, probe, _ = data
    put(path, {**read(path), "scope": "all", "max_attempts": 54, "soft_total_tokens": 108857334})
    path.with_suffix(".consumed").write_text(sha(path))
    put(root / "CD-preregistered/receipt.json", {"approval_sha256": sha(path), "commit": "test",
                                                "preflight_sha256": sha(probe)})
    monkeypatch.setattr(trial, "campaign", lambda *_: dict(status=outcome, stopped=False, unknown_usage=0,
                                                         known_tokens=1234, attempts=6))
    if outcome == "PASS":
        assert trial.authorized_stage(*data, "AD")[0]["arms"] == ["A", "D"]
    else:
        with pytest.raises(ValueError, match="prior phase"):
            trial.authorized_stage(*data, "AD")


def test_dispatch_bound_to_argv_and_both_clients(tmp_path):
    argv = ["--private", str(tmp_path / "private-c")]
    ticket = tmp_path / "private-c.ticket"
    expected = {"argv": canonical_sha(argv), "launcher": sha(launch.__file__),
                "client": sha(launch.CLIENT), "common": sha(launch.COMMON)}
    for field in expected:
        put(ticket, {**expected, field: "invalid"})
        with pytest.raises(ValueError):
            launch.consume(tmp_path / "private-c", argv)
    put(ticket, expected)
    launch.consume(tmp_path / "private-c", argv)
    with pytest.raises(FileExistsError):
        launch.consume(tmp_path / "private-c", argv)


def test_scoped_client_override_is_reverted():
    original_build = original.build
    with pytest.raises(ArithmeticError), launch.delivery():
        assert original.CLIENT == launch.CLIENT and original.build == launch.build
        raise ArithmeticError
    assert original.CLIENT == launch.COMMON and original.build == original_build


def test_pair_cost_failure_cannot_reach_independent_or_next_pair(data, monkeypatch):
    root, plan, path, probe, _ = data
    stage, grant, sessions = trial.authorized_stage(*data, "CD")
    stage["matched_budget"] = dict(tokens=500000, simulations=2, wall_seconds=600, tool_calls=50)
    plan.update(model="fixture", effort="medium", design="fixture")
    history = put(root / "history", {"rows": []})
    args = SimpleNamespace(history=history, approval=path, preflight=probe, key_dir=root / "keys")
    tasks, stamps = [], []
    for name in stage["tasks"]:
        trial_dir = root / ("source-" + name)
        challenge = put(trial_dir / "packet/challenge.json", {"challenge_id": name})
        put(trial_dir / "evaluator/seal.json", {"files": {"challenge.json": sha(challenge)}})
        cfg = put(trial_dir / "cfg", {})
        tasks.append({"challenge_id": name, "source_trial": str(trial_dir), "split": "development",
                      "packet_sha256": sha(challenge), "regression_plan_sha256": sha(cfg),
                      "config": str(cfg), "hardware_config": str(cfg), "hardware_config_sha256": sha(cfg)})
        stamps.append({"task": name})

    calls = []

    def fake(command, **kwargs):
        assert command[2] == "tools.final_trial.launch"
        private = Path(command[command.index("--private") + 1])
        launch.consume(private, command[3:])
        calls.append(private.name)
        put(private / "experiment.json", {"input_tokens": 120, "output_tokens": 12, "status": "PASS",
                                          "model_attempted": True})
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(trial, "checkout", lambda: "test")
    monkeypatch.setattr(trial.subprocess, "run", fake)
    monkeypatch.setattr(trial, "check_arm", lambda *_: {})
    monkeypatch.setattr(trial, "independent", lambda *_: pytest.fail("unqualified pair"))
    trial.run_stage(args, plan, stage, grant, tasks, stamps, sessions, read(probe))
    assert calls == ["private-c", "private-d"]
    summary = read(root / "CD/campaign-summary.json")
    assert summary["stop_reason"] and summary["known_actual_tokens"] == 264 and summary["not_started"] == 4


def test_first_pair_authorization_retains_the_full_denominator(data):
    path = data[2]
    put(path, {**read(path), "scope": "first_pair", "max_attempts": 2, "soft_total_tokens": 2178846})
    stage, grant, _ = trial.authorized_stage(*data, "CD")
    assert stage["planned_attempts"] == 6 and len(stage["tasks"]) == 3
    assert grant["max_attempts"] == 2
    assert grant["soft_total_tokens"] == 2 * grant["reserves"][stage["tasks"][0]]
    with pytest.raises(ValueError, match="outside approved scope"):
        trial.authorized_stage(*data, "AD")
