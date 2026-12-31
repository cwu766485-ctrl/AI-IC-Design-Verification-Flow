"""Offline tests of the evaluator, without using a public repository or a model."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.v19 import history_a as u
from tools.v14r5.packet import packet


def test_project_and_parent_lock(monkeypatch):
    inventory = u.cohort()
    assert len(inventory) == len({p["repo"].split("/")[0].lower() for p in inventory.values()}) == 3
    assert all(len(p["parent"]) == len(p["fix"]) == 40 for p in inventory.values())
    assert all(p["kind"] == "natural" for p in inventory.values())
    assert all(p["parent"] != p["fix"] for p in inventory.values())
    assert u.sha256(u.encoded(inventory)).hexdigest() == (
        "4835454fb3bb862f06c1b9dc0994fe27b6f65413602f2ec742d7fe9340564ef9")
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
    (0, [62, 105, 214], "a695e63dfce3eaa13dfac56b7b160adb86608936a1f8f67d93370ba132f78ae6"),
    (1, [96, 183, 288], "aae96b6b47bde9ed6b60cc557fb73bba179f06c9680e327ce99aa365bc724606"),
    (2, [16, 26, 48], "72a0d7394d625d4a03e26c6c061f22cb94ed8e07603b35fcb514a4dc00aeaacd"),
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


@pytest.mark.parametrize("split,initial", [(0,5),(1,1),(2,11)])
def test_period_reloads_and_recovers_from_dynamic_zero(split, initial):
    _, _, bench, values = u.pulse(split)
    assert values[0] == initial
    counts = [x & 0xffffffff for x in values]
    assert set(x >> 32 for x in values) == {0,1}
    assert any((before,now)==(0,1) for before,now in zip(counts,counts[1:]))
    assert any((before==0 and now>1) for before,now in zip(counts,counts[1:]))
    assert ".PULSE_PERIOD(0)" in bench if split==1 else ".PULSE_PERIOD(0)" not in bench


@pytest.mark.parametrize("split,top", [(0,7),(1,13),(2,15)])
def test_timer_per_mode_initialization_and_restart(split, top):
    _, _, bench, values = u.timer(split)
    steps = len(values)//3
    for index, initial in enumerate((0,top,0)):
        section=values[steps*index:steps*(index+1)]
        assert section[0]>>5 == section[3]>>5 == initial
        assert {x>>5 for x in section}==set(range(top+1))
        assert all(x & 3==0 for x in section[7:10])
        assert {x&3 for x in section} >= {0,1,2}
    assert bench.count("repeat(2) @(negedge clk); nr=1;")==3


@pytest.mark.parametrize("split", range(3))
def test_processor_checks_writes_by_transaction_and_stalls(split):
    _, _, bench, values = u.cpu(split)
    assert len(set(x>>8 for x in values))==len(values)
    assert all(x>>16==0x142 for x in values)
    assert "if (ready) response <= rom(addr)" in bench and "tick(0," in bench
    assert "while (i<" in bench
    assert "16'hfffc:" in bench and "16'hfffd:" in bench


def test_controls_keep_expected_values_and_remove_stall_or_noise(dataset,monkeypatch):
    def measure(target):
        bench = (target/'bench.sv').read_text()
        assert ("tick(0," in bench) != ("ready ? response : noise" in bench)
        return u.read(target/'case.json')['expected'],25
    monkeypatch.setattr(u,'measure',measure)
    controls=u.cpu_controls(dataset)
    assert len(controls)==12
    assert all(v['errors']==0 for v in controls.values())
    for mode in ('no_stall','held_response'):
        for suite in u.SPLITS:
            assert controls[suite+'_'+mode+'_fix']==controls[suite+'_'+mode+'_parent']
