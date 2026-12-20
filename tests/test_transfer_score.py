import pytest

from tools.v12.transfer.score import paired, static


def example():
    queries = [{"citations": [], "citation_failures": 0, "citation_checks": 0} for _ in range(3)]
    return {"spans": [["unit.sv", i, i] for i in range(1, 202)], "replies": queries,
            "audit": {"groups": [{"span": ["unit.sv", 1, 1], "bounds": [1, 201]}]}}


def test_ties_and_true_packet_boundaries():
    row = example()
    row["replies"][2]["citations"].append(["source/unit.sv", 1, 1])
    stats = static(row, 1, True)
    assert stats["physical_top5"] and not stats["top5"] and stats["mrr"] == 1/201
    assert not stats["tie_end_200"] and not stats["two"] and stats["third"]
    row["audit"]["groups"][0]["bounds"][1] = 200
    row["replies"][1]["citations"].append(["source/unit.sv", 1, 1])
    stats = static(row, 1, True)
    assert stats["tie_end_200"] and stats["two"] and not stats["first"]
    assert static(row, 2, True)["mrr"] == 1/201
    assert static(row, 2, False)["mrr"] == 1/2
    assert static(row, 500, True)["mrr"] == 0


def test_scope_is_not_silently_shrunk():
    with pytest.raises(ValueError, match="incomplete"):
        paired([])
    row = {"family": "a", "pair": "p", "variant": "plain"}
    with pytest.raises(ValueError, match="duplicate"):
        paired([row, row])
