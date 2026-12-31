"""Standalone public check of HWE result accounting, without accessing private runs."""
from collections import Counter
from pathlib import Path
import json
import re


def verify(data):
    cases = data["cases"]
    assert data["sha256"] == "89864f576c38eace67bf2f4b4279558621e12559b9fefc908ba8fc4be0164bf1"
    assert data["revision"] == "ef3f000af6abdb4a8b4ba6292069694f4d17f14d"
    sizes = {"lowRISC/ibex": 35, "openhwgroup/cva6": 35, "chipsalliance/caliptra-rtl": 16,
             "lowRISC/opentitan": 245, "chipsalliance/rocket-chip": 32, "OpenXiangShan/XiangShan": 54}
    assert len(cases) == len({row["id"] for row in cases}) == 417
    assert Counter(row["status"] for row in cases) == data["counts"]
    assert set(data["by_repository"]) == set(sizes)
    for repo, size in sizes.items():
        group = [row for row in cases if row["id"].split("#")[0] == repo]
        assert len(group) == size and Counter(row["status"] for row in group) == data["by_repository"][repo]
    assert sum(x["backend"] == "local-adapter" for x in cases) == 86
    for item in cases:
        assert item["split"] == "external_eval" and item["lineage"] == item["id"].split("/")[0]
        assert re.fullmatch("[a-f0-9]{40}", item["base"])
        assert item["status"] in {"UNSUPPORTED", "BLOCKED_ENV", "BLOCKED_SOURCE", "MISMATCH", "REPRODUCED"}
        if item["status"] == "UNSUPPORTED":
            assert item["backend"] in {"needs-VCS", "needs-Chisel"}
            continue
        assert item["backend"] == "local-adapter"
        if item["status"] == "BLOCKED_SOURCE":
            assert "before" not in item and "after" not in item
            continue
        for stage in ("before", "after"):
            arm = item[stage]
            assert all(re.fullmatch("[0-9a-f]{64}", arm[k]) for k in ("trace_sha256", "stdout_sha256"))
        passed = item["before"]["status"] == "FAIL" and item["after"]["status"] == "PASS"
        assert passed == (item["status"] == "REPRODUCED")
        if passed:
            assert not item["extra_parser_f2p"] and not item["reason"]
            assert 0 < item["before"]["rc"] < 124 and item["after"]["rc"] == 0
            for stage in ("before", "after"):
                arm = item[stage]
                assert all(arm[k] is True for k in ("compiler", "executed", "linked_execution", "setup"))
                assert arm["tests"] == item["f2p_count"] > 0
    return data["counts"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled.")
    print(verify(json.loads(Path(__file__).with_name("bench-results.json").read_text())))
