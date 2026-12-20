"""Pipeline safety checks with no formal case IDs, scores or external simulators."""
import json

import pytest

from tools.v12.transfer import simulate
from tools.v12.transfer.packets import seal
from tools.v12.transfer.predict import run
from tools.v12.transfer.score import dynamic_summary


def test_no_truth_fields_in_packet(tmp_path):
    config = seal(tmp_path, "module top; endmodule", "top", "z", "test")
    assert set(config) == {"compile", "ranking_mode", "evidence_mode", "signals"}
    inputs = json.loads((tmp_path / "challenge.json").read_text())["inputs"]
    assert set(inputs) == {"config.json", "source/unit.sv", "failure.log"}


@pytest.mark.parametrize("name", ["../bad", "a/b", "", ".."])
def test_worker_rejects_unsealed_paths(tmp_path, name):
    (tmp_path / "public.json").write_text(json.dumps({name: "bad"}))
    with pytest.raises(ValueError, match="packet seal"):
        run(tmp_path, tmp_path / "result")
    assert not (tmp_path / "result").exists()


def test_no_simulation_for_inaccurate_mutation_label(tmp_path, monkeypatch):
    monkeypatch.setattr(simulate, "run_sv", lambda *args: pytest.fail("unexpected simulation"))
    invalid = dict(rtl="a\nb", corrected="a\nd", target=1, stimulus="")
    assert not simulate.check_mutation(invalid, tmp_path)["ok"]


@pytest.mark.parametrize("outputs, ok", [
    (["STUCK\n", "EXIT\n"], True),
    (["STUCK\n", "STUCK\n"], False),
    (["STUCK\nEXIT\n", "EXIT\n"], False),
    (["", "EXIT\n"], False),
])
def test_differential_oracle_requires_both_arms(tmp_path, monkeypatch, outputs, ok):
    def fake_run(*args):
        return {"ok": True, "stdout": outputs.pop(0), "version": "test"}
    monkeypatch.setattr(simulate, "run_sv", fake_run)
    case = dict(rtl="a\nb", corrected="a\nd", target=2, stimulus="")
    assert simulate.check_mutation(case, tmp_path)["ok"] is ok


def test_incomplete_trace_collection_is_invalid():
    with pytest.raises(ValueError, match="incomplete"):
        dynamic_summary([{"scenario": "exercise"}])
