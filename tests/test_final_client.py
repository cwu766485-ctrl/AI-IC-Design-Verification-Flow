"""Run the deployed two-file client against a synthetic local gateway only."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from test_efficient_client import serve


@pytest.fixture
def client(tmp_path):
    tools = Path(__file__).resolve().parents[1] / "tools"
    shutil.copyfile(tools / "final_trial/client.py", tmp_path / "aicflow")
    shutil.copyfile(tools / "efficient/client.py", tmp_path / "common_client.py")
    (tmp_path / "exchange").mkdir()
    (tmp_path / "output").mkdir()
    public = tmp_path / "bundle/input"
    source = public / "source"
    source.mkdir(parents=True)
    (source / "a.sv").write_text("module sample;\nassign y = a;\nassign z = a;\n\n\n\nassign x = a;\nendmodule")
    (source / "b.sv").write_text("assign q = x;\n")
    (public / "failure.log").write_text("assign mismatch\n")
    (source / "trace.vcd").write_text("assign waveform\n")
    (source / "raw.sv").write_bytes(b"assign \0binary")
    (source / "private.sv").symlink_to(tmp_path / "private")
    (tmp_path / "private").write_text("assign secret")
    inputs = {str(p.relative_to(public)): sha256(p.read_bytes()).hexdigest()
              for p in public.rglob("*") if not p.is_symlink() and p.is_file()}
    (public / "challenge.json").write_text(json.dumps({"challenge_id": "fixture", "inputs": inputs}))
    (source / "unsealed.sv").write_text("assign unsealed;\n")

    def invoke(*args, stdin=None):
        return subprocess.run([sys.executable, "aicflow", *args], input=stdin or "", cwd=tmp_path,
                              text=True, capture_output=True, timeout=5)
    return invoke


def test_focus_merged_ranges_and_safe_paths(tmp_path, client):
    reply = {"status": "PASS", "text": "E2 requested source/a.sv:1-4\n1: 示例\nNEXT ./aicflow lines source/a.sv:6-8\n"}
    result, requests = serve(tmp_path, client, "focus", "^assign", "b.sv", "-C", "1", ".", "source/a.sv",
                             "--limit", "600", responses=[reply])
    assert result.returncode == 0 and result.stdout == reply["text"]
    assert requests == [{"action": "cite", "limit": 600, "ranges": [
        {"path": "source/b.sv", "start_line": 1, "end_line": 1},
        {"path": "failure.log", "start_line": 1, "end_line": 1},
        {"path": "source/a.sv", "start_line": 1, "end_line": 4},
        {"path": "source/a.sv", "start_line": 6, "end_line": 8},
    ]}]


def test_focus_line_offset_and_strict_byte_cap(tmp_path, client):
    result, requests = serve(tmp_path, client, "focus", "assign", "--hits", "1", "--skip", "1",
                             "-C", "0", "--limit", "4", responses=[{"status": "PASS", "text": "示例"}])
    assert result.returncode != 0 and not result.stdout
    assert requests == [{"action": "cite", "limit": 4, "ranges": [
        {"path": "source/a.sv", "start_line": 3, "end_line": 3}]}]


@pytest.mark.parametrize("args", [["["], ["assign", "../private"], ["assign", "source/private.sv"],
                                 ["secret"], ["assign", "--hits", "13"], ["assign", "--limit", "16001"]])
def test_invalid_focus_never_sends(tmp_path, client, args):
    result = client("focus", *args)
    assert result.returncode != 0 and "Traceback" not in result.stderr
    assert not list((tmp_path / "exchange").iterdir())


@pytest.fixture
def payload(tmp_path, client):
    result, requests = serve(tmp_path, client, "start",
                             responses=[{"status": "PASS", "text": "E1 failure\nE2 hypothesis #1\n"}])
    assert requests == [{"action": "brief"}] and result.returncode == 0
    return {"edits": [{"path": "a.sv", "old": "y = a", "new": "y = b"}],
            "class": "data", "module": "sample", "signal": "y", "cause": "wrong operand",
            "steps": ["observed mismatch", "operand differs"], "signals": ["y", "b"],
            "invariants": ["keep z"], "checks": ["replay"], "fix": "select b",
            "ids": ["E1", "E2"], "confidence": 0.8}


def test_repair_exact_edit_and_model_fields(tmp_path, client, payload):
    result, requests = serve(tmp_path, client, "repair", stdin=json.dumps(payload),
                             responses=[{"status": "PASS"}, {"status": "PATCH_SUBMITTED"}])
    assert result.returncode == 0, result.stderr
    assert requests == [{"action": "validate"}, {"action": "submit", "status": "PATCH_SUBMITTED"}]
    assert "+assign y = b;" in (tmp_path / "output/candidate.diff").read_text()
    assert "assign y = a;" in (tmp_path / "bundle/input/source/a.sv").read_text()
    report = json.loads((tmp_path / "output/diagnosis.json").read_text())
    assert report == {
        "schema_version": 1, "challenge_id": "fixture", "root_cause_class": "data",
        "primary_module": "sample", "primary_signal": "y", "causal_facts": payload["steps"],
        "patch_invariants": ["keep z"], "revalidation_stages": ["replay"],
        "diagnosis_details": {
            "root_cause": "wrong operand", "proposed_fix": "select b", "confidence": 0.8,
            "first_failure_cycle": "UNKNOWN", "failure_time": "UNKNOWN", "related_signals": ["y", "b"],
            "evidence_ids": ["E1", "E2"], "causal_propagation": payload["steps"],
        },
    }
    assert client("repair", stdin=json.dumps(payload)).returncode != 0
    assert len(list((tmp_path / "exchange").glob("evidence-request-*"))) == 3


def test_repair_stops_on_failed_validation(tmp_path, client, payload):
    payload.update(time_ns=1.5, cycle=2)
    result, requests = serve(tmp_path, client, "repair", stdin=json.dumps(payload), responses=[{"status": "FAIL"}])
    assert result.returncode != 0 and requests == [{"action": "validate"}]
    details = json.loads((tmp_path / "output/diagnosis.json").read_text())["diagnosis_details"]
    assert details["failure_time"] == {"value": 1.5, "unit": "ns"} and details["first_failure_cycle"] == 2
    assert not (tmp_path / "exchange/client-submission").exists()


@pytest.mark.parametrize("change", [
    {"steps": []}, {"time_ns": -1}, {"cycle": True}, {"confidence": float("nan")}, {"ids": ["E3"]},
    {"edits": [{"path": "a.sv", "old": "= a;", "new": "= b;"}]}, {"edits": []},
    {"edits": [{"path": "unsealed.sv", "old": "unsealed", "new": "x"}]},
    {"class": " "}, {"module": 0}, {"extra": "forged"},
])
def test_bad_repair_does_not_consume_validation(tmp_path, client, payload, change):
    payload.update(change)
    result = client("repair", stdin=json.dumps(payload))
    assert result.returncode != 0 and result.stderr and "Traceback" not in result.stderr
    assert not list((tmp_path / "output").iterdir())
    assert not (tmp_path / "exchange/client-finish").exists()
    assert len(list((tmp_path / "exchange").glob("evidence-request-*"))) == 1


def test_repair_requires_replay_and_complete_diagnosis(tmp_path, client, payload):
    del payload["cause"]
    result = client("repair", stdin=json.dumps(payload))
    assert result.returncode != 0 and "missing fields: cause" in result.stderr
    (tmp_path / "exchange/reply-1.json").unlink()
    result = client("repair", stdin=json.dumps(payload))
    assert result.returncode != 0 and "start first" in result.stderr
    assert not (tmp_path / "exchange/client-finish").exists()


def test_focus_reuses_brief_and_only_complete_cite_pages(tmp_path, client):
    brief = {"status": "PASS", "text": (
        "E3 hypothesis #1 | control y @4fs (public obligation) source/a.sv:2-3\n"
        "2: assign y = a;\n3: assign z = a;\n")}
    serve(tmp_path, client, "start", responses=[brief])
    page = {"status": "PASS", "text": (
        "E4 requested source/a.sv:1-1\n1: module sample;\nNEXT ./aicflow lines source/a.sv:4-4\n"),
        "next_ranges": [{"path": "source/a.sv", "start_line": 4, "end_line": 4}]}
    args = ("focus", "^assign", "a.sv", "-C", "1", "--hits", "2")
    result, requests = serve(tmp_path, client, *args, responses=[page])
    hint = "SEEN E3 source/a.sv:2-3\n"
    assert result.returncode == 0 and result.stdout == hint + page["text"]
    assert requests == [{"action": "cite", "limit": 3200 - len(hint.encode()), "ranges": [
        {"path": "source/a.sv", "start_line": 1, "end_line": 1},
        {"path": "source/a.sv", "start_line": 4, "end_line": 4},
    ]}]
    tail = {"status": "PASS", "text": "E5 requested source/a.sv:4-4\n4: \n"}
    result, requests = serve(tmp_path, client, *args, responses=[tail])
    hint = "SEEN E4 source/a.sv:1-1 | E3 source/a.sv:2-3\n"
    assert result.stdout == hint + tail["text"]
    assert requests == [{"action": "cite", "limit": 3200 - len(hint.encode()), "ranges": page["next_ranges"]}]
    result, requests = serve(tmp_path, client, *args, responses=[])
    assert result.returncode == 0 and not requests
    assert result.stdout == hint.rstrip() + " | E5 source/a.sv:4-4\n"
    result, requests = serve(tmp_path, client, "lines", "a.sv:1-1", responses=[page])
    assert result.stdout == page["text"] and requests[0]["ranges"] == [
        {"path": "source/a.sv", "start_line": 1, "end_line": 1}]


def test_focus_ignores_spurious_unpaired_or_inexact_receipts(tmp_path, client):
    exchange = tmp_path / "exchange"
    valid = "E9 requested source/a.sv:2-2\n2: assign y = a;\n"
    (exchange / ("evidence-reply-" + "0" * 32)).write_text(json.dumps({"status": "PASS", "text": valid}))
    (exchange / ("evidence-request-" + "a" * 32)).write_text(json.dumps({
        "action": "cite", "ranges": [{"path": "source/b.sv", "start_line": 2, "end_line": 2}]}))
    (exchange / ("evidence-reply-" + "a" * 32)).write_text(json.dumps({"status": "PASS", "text": valid}))
    for i, body in enumerate([valid.replace("= a", "= b"), valid.replace("2-2", "2-3"),
                               valid.replace("2: assign", "1: assign"), "E9 in a prose mention\n"], 1):
        nonce = str(i) * 32
        (exchange / ("evidence-request-" + nonce)).write_text(json.dumps({
            "action": "cite", "ranges": [{"path": "source/a.sv", "start_line": 2, "end_line": 3}]}))
        (exchange / ("evidence-reply-" + nonce)).write_text(json.dumps({"status": "PASS", "text": body}))
    result, requests = serve(tmp_path, client, "focus", "assign y", "-C", "0",
                             responses=[{"status": "PASS", "text": valid}])
    assert result.stdout == valid
    assert requests == [{"action": "cite", "limit": 3200, "ranges": [
        {"path": "source/a.sv", "start_line": 2, "end_line": 2}]}]
    (tmp_path / "bundle/input/source/a.sv").write_text("module sample;\nassign y = b;\n")
    result = client("focus", "assign y", "-C", "0")
    assert result.returncode != 0 and "seal mismatch" in result.stderr and "SEEN" not in result.stdout


def test_focus_plan_byte_limit_conflicts_and_fragmentation():
    from tools.final_trial.client import focus_plan

    path = "source/示例.sv"
    ranges = [{"path": path, "start_line": 2, "end_line": 27}]

    def reply(alias, lo, hi):
        return {"status": "PASS", "text": f"E{alias} requested {path}:{lo}-{hi}\n" +
                "".join(f"{n}: abc\n" for n in range(lo, hi + 1))}
    known = [reply(2, 1, 2), reply(3, 2, 5), reply(4, 7, 30)]
    hint = f"SEEN E3 {path}:2-5 | E4 {path}:7-30\n"
    planned = [{"path": path, "start_line": 6, "end_line": 6}]
    assert focus_plan(ranges, reversed(known), 2000) == (planned, hint, 2000 - len(hint.encode()))
    assert focus_plan(ranges, known, 40) == (ranges, "", 40)
    assert focus_plan(ranges, known + [reply(2, 1, 4)], 2000) == (ranges, "", 2000)
    partial = [reply(n, n, n) for n in range(3, 28, 2)]
    assert focus_plan(ranges, partial, 16000) == (ranges, "", 16000)
    assert focus_plan(ranges, [{**known[1], "status": "FAIL"}], 2000) == (ranges, "", 2000)
    assert focus_plan(ranges, [{**known[1], "text": "NEXT ./aicflow lines source/a.sv:1-9\n"}], 2000) == (
        ranges, "", 2000)
