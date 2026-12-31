"""Offline tests of the evaluator, without using a public repository or a model."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v17 import upstream as u


def test_project_and_parent_lock(monkeypatch):
    inventory = u.cohort()
    assert len(inventory) == len({p["repo"].split("/")[0].lower() for p in inventory.values()}) == 3
    assert all(len(p["parent"]) == len(p["fix"]) == 40 for p in inventory.values())
    assert all(p["parent"] != p["fix"] for p in inventory.values())
    assert u.sha256(u.encoded(inventory)).hexdigest() == (
        "ec4b55b112c10c917ace4f8c828771ecc0bd05fc9683b6d6f8b657ef20ef1d89")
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
        assert set(u.packet(public)) == names | {"bench.sv", "case.json"}
        for name in names:
            assert (public / name).read_bytes() == b"old"
            assert (root / "private/rtl" / name).read_bytes() == b"new"
        for text in [(root / "spec.md").read_text(), (public / "bench.sv").read_text()]:
            assert all(token not in text for token in (key, p["repo"], p["fix"], p["parent"]))
        assert {f.name for f in (root / "stress").iterdir()} == {"bench.sv", "case.json"}


@pytest.mark.parametrize("index,counts,check", [
    (0, [72,154,383], "fa2059b01d3a381a14d1ae7eff2a790508e77aa5604358fb57ebd02b1c458ce5"),
    (1, [817,1723,1058], "cec689b7500dae9372c540f73ca70817cf39edcfee01af23ad9f888f430021a9"),
    (2, [24,66,153], "ccae4f29c8468d67d9d9d53ee7b2e2d4bf7fba9a3ffd73440766c6f4aea67639"),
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
