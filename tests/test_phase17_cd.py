"""The offline gateway check and trial authorization use synthetic inputs here."""
import json
from types import SimpleNamespace

import pytest

from runtime.hardware_gateway import HardwareGateway
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from runtime.telemetry import Budget, Telemetry
from tools import phase17_cd as cd
from tools import phase17_trial as trial


def write(path, data):
    path.write_text(json.dumps(data))
    return path


@pytest.fixture
def trial_case(tmp_path):
    cfg = write(tmp_path / "source.json", {"ranking_mode": "R5", "other": 15})
    task = {"challenge_id": "demo", "split": "development", "hardware_config": str(cfg),
            "hardware_config_sha256": sha(cfg)}
    plan = {"runtime_policy": {"ranking_mode": "R12", "evidence_mode": "E5"},
            "development_analysis_config_sha256": {"demo": canonical_sha(
                {"ranking_mode": "R12", "evidence_mode": "E5", "other": 15})}}
    return cfg, task, plan


def test_staging_preserves_original_and_binds_bytes(tmp_path, trial_case):
    cfg, task, plan = trial_case
    staged = cd.stage_config(task, plan, tmp_path)
    assert sha(cfg) == task["hardware_config_sha256"]
    assert read(cfg)["ranking_mode"] == "R5"
    assert read(staged["hardware_config"])["other"] == 15
    assert sha(staged["hardware_config"]) == plan["development_analysis_config_sha256"]["demo"]
    with pytest.raises(FileExistsError):
        cd.stage_config(task, plan, tmp_path)


@pytest.mark.parametrize("change", ["split", "source", "policy"])
def test_staging_rejects_drift(tmp_path, trial_case, change):
    cfg, task, plan = trial_case
    if change == "source":
        cfg.write_text("{}")
    elif change == "policy":
        plan["runtime_policy"]["evidence_mode"] = "E0"
    else:
        task["split"] = "heldout"
    with pytest.raises(ValueError):
        cd.stage_config(task, plan, tmp_path)


def test_catalog_order_and_scope(tmp_path):
    dev = {"challenge_id": "d", "split": "development"}
    other = {"challenge_id": "o", "split": "heldout"}
    args = SimpleNamespace(catalog=write(tmp_path / "catalog.json", [other, dev]))
    assert cd.task_list(args, {"tasks": ["d"]}) == [dev]
    with pytest.raises(ValueError):
        cd.task_list(args, {"tasks": ["o"]})
    write(args.catalog, [dev, dev])
    with pytest.raises(ValueError):
        cd.task_list(args, {"tasks": ["d"]})


def test_exchange_verifies_exact_response_and_receipt(tmp_path):
    gateway = HardwareGateway.__new__(HardwareGateway)
    gateway.exchange = tmp_path / "exchange"
    gateway.exchange.mkdir()
    gateway.private = tmp_path
    gateway.telemetry = Telemetry(Budget(500000, 50, 2, 600))
    gateway.submission, gateway.mode = None, "hardware"
    gateway.replay = cd.NoReplay()
    gateway.handled, gateway.receipts = set(), []
    gateway.debug = SimpleNamespace(query=lambda request: {"message": "合法波形"})
    reply, digest = cd.exchange_query(gateway, {"action": "investigate"})
    assert digest == canonical_sha(reply)
    receipt = gateway.receipts[0]
    for change in ({"id": "../other"}, {"reply_sha256": "0" * 64}, {"status": "TOOL_FAILURE"}):
        with pytest.raises(ValueError):
            cd.check_response(tmp_path, {**receipt, **change})


def test_plan_only_is_not_a_grant(tmp_path):
    args = SimpleNamespace(preflight=write(tmp_path / "preflight.json", {}),
                           approval=write(tmp_path / "approval.json", {"plan_only": True}),
                           root=tmp_path / "run")
    stage = {"tasks": ["a", "b", "c"], "planned_attempts": 6,
             "reserves": {"a": 1087473, "b": 2884535, "c": 770684}}
    with pytest.raises(ValueError):
        trial.check_approval(args, stage)
    grant = dict(registration=cd.REGISTRATION, authorization="APPROVED", stage="CD",
                 split="development", tasks=stage["tasks"], arms=["C", "D"],
                 stop_on_failed_pair=True, preflight_sha256=sha(args.preflight),
                 campaign=str(args.root.resolve()), max_attempts=6, soft_total_tokens=9485384)
    write(args.approval, grant)
    assert trial.check_approval(args, stage) == grant
    for change in (dict(tasks=["c", "b", "a"]), dict(max_attempts=7), dict(stage="AD"),
                   dict(stop_on_failed_pair=False), dict(soft_total_tokens=9485385)):
        write(args.approval, {**grant, **change})
        with pytest.raises(ValueError):
            trial.check_approval(args, stage)


def test_registration_checks_gate_and_plan_digest(monkeypatch, tmp_path):
    args = SimpleNamespace(catalog=None, history=None, offline=None, phase9_results=None,
                           plan=write(tmp_path / "plan.json", {"eligible": True, "source_commit": "a",
                               "stages": [{"id": "CD", "split": "development", "arms": ["C", "D"]}]}))
    with pytest.raises(ValueError, match="unregistered"):
        cd.confirm_registration(args)
    monkeypatch.setattr(cd, "REGISTRATION", sha(args.plan))
    monkeypatch.setattr(cd, "make_plan", lambda *a: {**read(args.plan), "source_commit": "b"})
    assert cd.confirm_registration(args)[1]["id"] == "CD"
    monkeypatch.setattr(cd, "make_plan", lambda *a: {**read(args.plan), "eligible": False})
    with pytest.raises(ValueError, match="changed"):
        cd.confirm_registration(args)


def test_preflight_seals_all_arms_and_queries(tmp_path):
    name = "task"
    raw = write(tmp_path / "task.json", {"packets": {cd.FORMAL: {
        "queries": [{"reply_sha256": i} for i in "abc"]}}})
    plan = {"development_analysis_config_sha256": {name: "cfg"},
            "candidate_ranking_sha256": {name: "rank"}, "ranking_artifact_sha256": {raw.name: sha(raw)}}
    row = {"task": name, "analysis_config_sha256": "cfg", "ranking_sha256": "rank",
           "C": ["control1", "control2"], "D": list("abc")}
    record = {"registration": cd.REGISTRATION, "model_sessions": 0,
              "preflight_sha256": sha(cd.__file__), "results": [row]}
    tasks = [{"challenge_id": name}]
    trial.verify_probe(record, plan, tasks, tmp_path)
    for change in (dict(C=[]), dict(D=list("acb")), dict(ranking_sha256="changed")):
        with pytest.raises(ValueError):
            trial.verify_probe({**record, "results": [{**row, **change}]}, plan, tasks, tmp_path)
    with pytest.raises(ValueError):
        trial.verify_probe({**record, "results": []}, plan, tasks, tmp_path)
