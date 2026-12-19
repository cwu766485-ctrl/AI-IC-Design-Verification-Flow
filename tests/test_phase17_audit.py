import json

import pytest

from runtime.phase16f import canonical_sha
from runtime.phase17 import sha
from tools.phase17_audit import delivery, replay_events
from tools.phase17_trial import audit_arm


@pytest.fixture
def exchange(tmp_path):
    pair = tmp_path / "demo-r1"
    private = pair / "private-d"
    public = pair / "arm-d/exchange"
    public.mkdir(parents=True)
    trusted = private / "evidence-responses"
    trusted.mkdir(parents=True)
    (private / "hardware-submitted").mkdir()
    (private / "hardware-submitted/diagnosis-with-ids.json").write_text(
        json.dumps({"diagnosis_details": {"evidence_ids": ["test-id"]}}))
    name = "e" * 32
    request = {"action": "investigate"}
    reply = {"packet": {"items": [{"id": "test-id", "kind": "RTL", "content": {"rank": 1}}]}}
    (public / ("evidence-request-" + name)).write_text(json.dumps(request))
    path = trusted / (name + ".json")
    path.write_text(json.dumps(reply))
    (public / ("evidence-reply-" + name)).write_bytes(path.read_bytes())
    row = dict(id=name, request=request, reply_sha256=sha(path), status="PASS")
    (private / "hardware-queries.json").write_text(json.dumps([row]))
    return private, public, [row], [canonical_sha(reply)]


def test_delivered_and_cited_are_observed_separately(exchange):
    private, public, rows, expected = exchange
    result = delivery(*exchange)
    assert result["rank_one_delivered"] and result["rank_one_id_in_submission"]
    (private / "hardware-submitted/diagnosis-with-ids.json").write_text(
        json.dumps({"diagnosis_details": {"evidence_ids": ["another-id"]}}))
    assert delivery(*exchange)["rank_one_id_in_submission"] is False
    rows[0]["request"] = {"action": "state"}
    (public / ("evidence-request-" + rows[0]["id"])).write_text(json.dumps(rows[0]["request"]))
    assert delivery(*exchange)["rank_one_delivered"] == "NOT_OBSERVED"


def test_delivery_rejects_modified_copy_or_extra_receipt(exchange):
    private, public, rows, expected = exchange
    with pytest.raises(ValueError):
        delivery(private, public, rows * 2, expected)
    with pytest.raises(ValueError):
        delivery(private, public, rows, ["wrong"])
    (public / ("evidence-reply-" + rows[0]["id"])).write_text("{}")
    with pytest.raises(ValueError):
        delivery(*exchange)


def test_arm_requires_correct_config_and_mode(tmp_path, exchange):
    private, _, _, expected = exchange
    task = dict(challenge_id="demo", hardware_config_sha256="registered", packet_sha256="input")
    plan = dict(model="sample", effort="medium")
    stage = dict(matched_budget={"tokens": 100})
    record = dict(arm="D", hardware_config_sha256="registered", packet_sha256="input",
                  model_identifier="sample", reasoning_effort="medium", budget=stage["matched_budget"],
                  evidence_mode="hardware")
    record["hardware-queries.json_sha256"] = sha(private / "hardware-queries.json")
    assert audit_arm(tmp_path, task, "D", record, {"D": expected}, plan, stage) == "MATCH"
    for change in (dict(evidence_mode="basic"), dict(hardware_config_sha256="stale")):
        with pytest.raises(ValueError):
            audit_arm(tmp_path, task, "D", {**record, **change}, {"D": expected}, plan, stage)


def test_usage_replay_counts_cached_input_once_and_preserves_unknown(tmp_path):
    path = tmp_path / "events.jsonl"
    record = dict(session_id="demo", input_tokens=50, cached_input_tokens=30, output_tokens=8,
                  event_count=2, tool_calls=0, budget=dict(tokens=100, tool_calls=5,
                                                         simulations=1, wall_seconds=10))
    events = [dict(type="thread.started", thread_id="demo"),
              dict(type="turn.completed", usage=dict(input_tokens=50, cached_input_tokens=30, output_tokens=8))]
    path.write_text("\n".join(map(json.dumps, events)))
    assert replay_events(path, record) == 58
    with pytest.raises(ValueError):
        replay_events(path, {**record, "input_tokens": 20})
    path.write_text(json.dumps(events[0]))
    assert replay_events(path, dict(record, input_tokens="UNKNOWN", cached_input_tokens="UNKNOWN",
                                    output_tokens="UNKNOWN", event_count=1)) is None


def test_only_full_reply_counts_towards_gateway_stdout(exchange):
    from tools.phase17_audit import exposure

    private, public, rows, _ = exchange
    data = (public / ("evidence-reply-" + rows[0]["id"])).read_text() + "\n"
    events = [dict(type="item.completed", item=dict(type="command_execution", aggregated_output=x))
              for x in (data, data, "extra" + data, None)]
    (private / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    assert exposure(private) == {"command_output_bytes": 3 * len(data) + 5,
                                 "exact_gateway_stdout_bytes": len(data), "exact_gateway_outputs": 1,
                                 "unmeasured_outputs": 1}


def test_citation_overlap_distinguishes_later_broader_reference(tmp_path, exchange):
    from tools.phase17_audit import citation_overlap

    private, _, rows, _ = exchange
    packet = private / "evidence-responses" / (rows[0]["id"] + ".json")
    top = {"path": "example.sv", "start_line": 10, "end_line": 11}
    broader = {**top, "start_line": 8}
    packet.write_text(json.dumps({"items": [
        {"kind": "RTL", "content": {"rank": 1, "citation": top}, "id": "initial"}]}))
    second = "1" * 32
    (private / "evidence-responses" / (second + ".json")).write_text(json.dumps({
        "items": [{"kind": "CITATION", "id": "test-id", "content": broader}]}))
    (private / "hardware-queries.json").write_text(json.dumps(rows + [dict(id=second)]))
    (private / "returned").mkdir()
    path = private / "returned/diagnosis.json"
    path.write_text(json.dumps({"diagnosis_details": {"supporting_evidence": [broader]}}))
    (private / "experiment.json").write_text(json.dumps({"returned_hashes": {"diagnosis.json": sha(path)}}))
    assert citation_overlap(private.parent)["D"] == dict(
        overlap_ranks=[1], directly_cited_ranks=[], first_top_overlap_query=1, first_cited_top_overlap_query=2)
    path.write_text("{}")
    with pytest.raises(ValueError, match="changed diagnosis"):
        citation_overlap(private.parent)
