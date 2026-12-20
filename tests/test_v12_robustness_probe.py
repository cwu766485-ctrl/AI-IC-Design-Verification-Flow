"""The post-freeze diagnostic must keep negative observations visible."""
from tools.v12.robustness_probe import run


def test_probe_is_repeatable_and_contains_all_cases():
    result = run()
    assert result == run()
    wording = result["static_wording"]
    assert len(wording) == 9
    assert sum(row["expected_activation"] for row in wording) == 6
    assert all(row["quoted_static_hypotheses"] == row["supported_lines"] for row in wording)
    assert result["metadata"]["invariant"]
    assert not result["no_wait"]["activated"]
    assert result["alternate_rtl"]["activated"]
    assert result["budget_order"]["original"]["pool_truncated"]
    assert result["budget_order"]["renamed"]["static_truncated"]
