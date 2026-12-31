"""Offline tests of the evaluator, without using a public repository or a model."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v18 import upstream as u
from tools.v14r5.packet import packet


def test_project_and_parent_lock(monkeypatch):
    inventory = u.cohort()
    assert len(inventory) == len({p["repo"].split("/")[0].lower() for p in inventory.values()}) == 3
    assert all(len(p["parent"]) == len(p["fix"]) == 40 for p in inventory.values())
    assert all(p["kind"] == "natural" for p in inventory.values())
    assert all(p["parent"] != p["fix"] for p in inventory.values())
    assert u.sha256(u.encoded(inventory)).hexdigest() == (
        "59989cd43b95a12812c22a4e0153e7f2c5149ea81adfe7908d952d37c231c6c0")
    monkeypatch.setattr(u, "SELECTION", u.SELECTION + "\n")
    with pytest.raises(ValueError, match="selection drift"):
        u.cohort()


def test_wrong_first_parent_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "subprocess", SimpleNamespace(check_output=lambda args: b"wrong\n"))
    with pytest.raises(ValueError, match="wrong parent"):
        u.generate(tmp_path / "repos", tmp_path / "data")
    assert not (tmp_path / "data" / "ids.json").exists()


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    inventory = u.cohort()
    by_repo = {str(tmp_path / p["repo"]): p for p in inventory.values()}

    def fetch(cmd):
        assert cmd[:5] == ["git", "--no-replace-objects", "-c", "protocol.allow=never", "-C"]
        p = by_repo[cmd[5]]
        if cmd[6] == "rev-parse":
            assert cmd[7:] == [p["fix"] + "^1"]
            return p["parent"].encode()
        assert cmd[6:8] == ["cat-file", "blob"]
        version, path = cmd[8].split(":")
        assert path in p["paths"]
        assert version in (p["parent"], p["fix"])
        return b"old" if version == p["parent"] else b"new"

    monkeypatch.setattr(u, "subprocess", SimpleNamespace(check_output=fetch))
    out = tmp_path / "data"
    u.generate(tmp_path, out)
    return out


def test_public_tree_has_no_solution_or_heldout_inputs(dataset):
    inventory = u.cohort()
    assert u.read(dataset / "ids.json") == list(inventory)
    assert u.read(dataset / "export/projects.json") == inventory
    for key, p in inventory.items():
        root = dataset / key
        public = root / "public"
        names = {Path(x).name for x in p["paths"]}
        assert set(packet(public)) == names | {"bench.sv", "case.json"}
        for name in names:
            assert (public / name).read_bytes() == b"old"
            assert (root / "private/rtl" / name).read_bytes() == b"new"
        for text in [(root / "spec.md").read_text(), (public / "bench.sv").read_text()]:
            assert all(token not in text for token in (key, p["repo"], p["fix"], p["parent"]))
        assert {f.name for f in (root / "stress").iterdir()} == {"bench.sv", "case.json"}


@pytest.mark.parametrize("index,counts,check", [
    (0, [40, 100, 180], "5f534a252b181bb7b4dec325aaad3b962bc94bddfbc113b4b4cfb5ffe4b509ac"),
    (1, [56, 106, 226], "692adea535a7ad6fcbf6b90f2e6cc67a1d1cfec1496df4e484b9b9303c87079d"),
    (2, [48, 91, 213], "5f81ea06c59e76056658bf6a0a6dc64dc5d27399819875178019711739653c02"),
])
def test_independent_frozen_stimuli_and_expected_values(dataset, index, counts, check):
    root = dataset / list(u.cohort())[index]
    signatures = [[u.digest(root / s / n) for n in ("bench.sv", "case.json")] for s in u.SPLITS]
    assert len({x[0] for x in signatures}) == len({x[1] for x in signatures}) == 3
    assert u.sha256(u.encoded(signatures)).hexdigest() == check
    assert [len(u.read(root / s / "case.json")["expected"]) for s in u.SPLITS] == counts


@pytest.mark.parametrize("defect", ["insensitive", "fixed_failure", "truncated", "width_change"])
def test_reject_invalid_stress_evidence(dataset, monkeypatch, defect):
    def measure(target):
        case = u.read(target / "case.json")
        original = (target / case["files"][0]).read_bytes() == b"old"
        expected = case["expected"]
        if (original and defect != "insensitive") or defect == "fixed_failure":
            expected[-1] ^= 1
        if defect == "truncated":
            expected.pop()
        return expected, 16 + int(original and defect == "width_change")

    monkeypatch.setattr(u, "measure", measure)
    with pytest.raises(ValueError, match="pressure test|zip|inconsistent widths"):
        u.stress_check(dataset)


@pytest.mark.parametrize("split", range(3))
def test_protocol_observations_have_exercised_all_lanes(split):
    _, _, _, values = u.memory(split)
    assert len(values) > 0
    assert {x >> 64 & 15 for x in values} == {0, 1, 2, 4, 8, 3, 12, 15}
    assert {x >> 68 for x in values} == {0, 1}
    assert max(x & 0xffffffff for x in values) >= 0xffffff80
    assert 0 in values


@pytest.mark.parametrize("split,reset", [(0, 0x52), (1, 0x10ab), (2, 0x17d5191f)])
def test_registered_hold_bypass_and_nonzero_reset(split, reset):
    _, _, _, values = u.bypass(split)
    assert values[:2] == [reset, reset]
    assert values[2:6] == [values[2]] * 4
    assert values[6] == values[7] != reset
    assert values[8:12] == [reset] * 4


@pytest.mark.parametrize("split,length", [(0, 3), (1, 2), (2, 11)])
def test_delay_observed_after_exactly_enabled_length(split, length):
    _, _, _, values = u.pipeline(split)
    assert values[:length] == [0] * length
    assert values[length] == 1
    assert len(set(values[length:])) == 2
