"""Post-run view attribution only. No real inputs."""
import json
import pytest
from runtime.phase17 import sha
from tools.phase17_efficiency_audit import evidence


@pytest.fixture
def delivery(tmp_path):
    def write(path, value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(value))
        return path
    key = "b"*32
    private = tmp_path/"private"
    exchange = tmp_path/"exchange"
    payload = {"status":"PASS", "text":"E1 first public failure\nE2 hypothesis #1 source/a.sv:2-2\n2: value\nE3 context before #1\n"}
    request = {"action":"brief"}
    write(exchange/("evidence-request-"+key),request)
    write(exchange/("evidence-reply-"+key),payload)
    response = write(private/"evidence-responses"/(key+".json"),payload)
    write(private/"hardware-submitted/diagnosis-with-ids.json",{"diagnosis_details":{"evidence_ids":["E2","E3","E9"]}})
    write(private/"events.jsonl", {"type":"item.completed","item":{"type":"command_execution",
          "command":"./aicflow start && ./aicflow find PRIVATE", "aggregated_output":"replay PASS\n"+payload["text"]}})
    return private, exchange, [{"id":key,"reply_sha256":sha(response),"request":request,"status":"PASS"}]


def test_citation_vs_displayed_context(delivery):
    stats = evidence(*delivery)
    assert stats["cited_initial_ranks"] == [1]
    assert stats["cited_from_initial"] == 2 and stats["cited_ids"] == 3
    assert stats["whole_brief_in_observed_stdout"]
    assert stats["observed_shell_commands_by_first_verb"] == {"start": 1}
    assert "PRIVATE" not in json.dumps(stats)
    (delivery[0]/"events.jsonl").write_text("")
    assert not evidence(*delivery)["whole_brief_in_observed_stdout"]


def test_changed_delivery_is_rejected(delivery):
    next(delivery[1].glob("evidence-reply-*")).write_text("{}")
    with pytest.raises(ValueError):
        evidence(*delivery)


def test_unobserved_first_request_is_not_a_hit(tmp_path):
    (tmp_path / "events.jsonl").write_text("")
    metrics = evidence(tmp_path, tmp_path, [])
    assert metrics["initial_delivery"] == "NOT_OBSERVED"
