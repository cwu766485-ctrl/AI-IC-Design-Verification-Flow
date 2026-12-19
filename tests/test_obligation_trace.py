"""Small independent fixtures, with no benchmark or reviewer paths."""

from types import SimpleNamespace
import pytest

from runtime.evidence.evidence_store import EvidenceStore
from runtime.localization.obligation_trace import (
    Observation,
    SampledSlicer,
    promote,
    spec_bindings,
    number,
    interfaces,
    obligation_suite,
)
from runtime.phase16r import verify_scope


def rows():
    return [dict(path="unit.sv", start_line=n, end_line=n, rank=n, score=1 / n) for n in range(1, 10)]


def witness(row, level=0):
    return dict(
        **row,
        priority=level,
        family="test",
        signal="top.q",
        basis="public obligation",
        event_id="f",
        evidence_id="r",
        trace_time_fs=5,
    )


def test_no_support_preserves_every_byte_and_pool_may_not_grow():
    base = rows()
    assert promote(base, []) == (base, [])
    with pytest.raises(ValueError, match="outside"):
        promote(base, [witness({**base[0], "end_line": 99})])
    with pytest.raises(ValueError, match="duplicate"):
        promote(base + [base[0]], [])


def test_promotion_is_stable_and_whole_ties_stop():
    base = rows()
    votes = [witness(base[-1])] + [witness(r, 1) for r in base[1:6]]
    ranked, selected = promote(base, votes)
    assert [r["start_line"] for r in ranked] == [9, *range(1, 9)]
    assert len(selected) == 1
    assert promote(base, votes[::-1]) == (ranked, selected)
    assert promote(base, [witness(r) for r in base[1:7]]) == (base, [])
    assert ranked[0]["score"] == base[-1]["score"]


def test_scope_must_be_frozen_before_evaluation():
    names = list("abcdef")
    seal = {"tasks": names, "sha256": {n + ".json": "digest" for n in names}}
    verify_scope(seal)
    with pytest.raises(ValueError):
        verify_scope({**seal, "tasks": names[:-1]})
    with pytest.raises(ValueError):
        verify_scope({**seal, "sha256": {}})


def test_obligations_require_both_independent_spec_and_symptom():
    assert not spec_bindings("valid changes", "timeout", {"xor_mask": 1})
    assert not spec_bindings("FIFO transports in order without modification", "ok", {"xor_mask": 0})
    assert not spec_bindings(
        "Drain all reads before completion.", "completed with 0 accepted reads outstanding", {}
    )
    assert "drain" in spec_bindings(
        "Drain reads before completion.", "completed with 2 reads in flight", {}
    )
    assert "residency" in spec_bindings("Retain all resident lines. Complete requests.", "Timeout", {})
    assert not spec_bindings("Retain all resident lines. Complete requests.", "Data error", {})
    assert interfaces({"x_valid", "y_ready"}, ("valid", "ready")) == []


def test_constants_do_not_turn_unknown_or_unobserved_values_into_zero():
    graph = SimpleNamespace(
        nodes={"c": {"kind": "PARAMETER", "value": "4'b11", "width": 4}}, constructs=[], edges=[]
    )
    model = SampledSlicer(graph)
    model.constants = {"enum": "010"}
    assert model.value("c", None, 0, True) == "0011"
    assert model.value("enum", None, 0, True) == "010"
    assert model.value("c", {"kind": "element", "index": "0"}, 0, True) is None
    assert all(number(v) is None for v in ("x1", "10z", "", None))


def test_no_clock_or_missing_spec_preserves_exact_r11():
    debug = SimpleNamespace(wave=None, ranking_suite={"R11": rows()})
    assert all(r == rows() for r in obligation_suite(debug).values())
    assert debug.obligation_audit["status"] == "NO_WAVEFORM"


def test_reset_and_unknown_epochs_are_not_accepts():
    o = Observation.__new__(Observation)
    c = {"reset": "r", "valid": "v", "ready": "a", "domain": "clock"}
    o.edges = lambda _: range(4)
    v = {"r": [0, 1, 0, 1], "v": [1, 1, 0, 1], "a": [1, 1, 0, 1]}
    o.val = lambda n, t: v[n][t]
    assert o.accepted(c) == [3]
    v["a"][-1] = None
    assert o.accepted(c) is None
    assert o.accepted({**c, "reset": None}) is None


@pytest.mark.parametrize(
    "mutation,expected",
    [
        ("none", True),
        ("slot", False),
        ("mask", False),
        ("reset", False),
        ("unknown", False),
        ("overwrite", False),
        ("wrong_clock", False),
        ("identity", False),
    ],
)
def test_dual_clock_transport_replays_only_exact_last_write(tmp_path, mutation, expected):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.waveform import read_vcd

    source = tmp_path / "source"
    source.mkdir()
    sv = source / "queue.sv"
    sv.write_text("""module queue(input logic wc,rc,n,put,get,go,ok,wi,ri,
 input logic [3:0] payload, output logic [3:0] delivered);
 logic [3:0] cells[0:1];
 always_ff @(posedge wc) if(n && put && go)
   cells[wi] <= payload ^ 2;
 assign delivered = cells[ri];
endmodule
""".replace("payload ^ 2", "payload" if mutation == "identity" else "payload ^ 2"))
    manifest = CompileManifest.from_vcs(source, ["vcs", sv.name], "queue", rtl_files=[sv.name])
    driver, comp, report = compile_rtl(source, manifest)
    assert not report["errors"]
    graph = build(comp, driver.sourceManager, source)
    declarations = {
        "wc": "a",
        "rc": "b",
        "n": "c",
        "put": "d",
        "get": "e",
        "go": "f",
        "ok": "g",
        "wi": "h",
        "ri": "i",
        "payload": "j",
        "delivered": "k",
    }
    inputs = ["$timescale 1 ns $end", "$scope module queue $end"]
    for n, code in declarations.items():
        width = 4 if code in "jk" else 1
        inputs.append(f"$var wire {width} {code} {n} $end")
    inputs += [
        "$upscope $end",
        "$enddefinitions $end",
        "#0",
        "0a",
        "0b",
        "0c",
        "0d",
        "0e",
        "1f",
        "1g",
        "0h",
        "1i" if mutation == "slot" else "0i",
        "b0011 j",
        "bxxxx k",
        "#1",
        "1a",
        "#2",
        "1b",
        "#3",
        "0a",
        "0b",
        "1c",
        "1d",
        "#4",
        "1a",
        "b0001 k",
        "#5",
        "0a",
        "1d" if mutation == "overwrite" else "0d",
        "1e",
    ]
    if mutation == "reset":
        inputs += ["0c", "#6", "1c"]
    if mutation == "unknown":
        inputs += ["xg"]
    inputs += ["#7", "1a", "#8", "1b"]
    path = tmp_path / "trace.vcd"
    path.write_text("\n".join(inputs) + "\n")
    wave = read_vcd(path)
    aliases = {n: n for n in wave.signals}
    protocols = [
        {
            "kind": "handshake",
            "valid": "queue.put",
            "ready": "queue.go",
            "domain": "w",
            "reset": "queue.n",
            "payload": ["queue.payload"],
        },
        {
            "kind": "handshake",
            "valid": "queue.get",
            "ready": "queue.ok",
            "domain": "r",
            "reset": "queue.n",
            "payload": ["queue.delivered"],
        },
    ]
    if mutation == "wrong_clock":
        protocols[0]["domain"] = "r"
    config = {
        "aliases": aliases,
        "waveform": {
            "path": path.name,
            "contracts": protocols,
            "domains": {"w": {"signal": "queue.wc"}, "r": {"signal": "queue.rc"}},
        },
    }
    pool = [
        dict(**a["source"], rank=i)
        for i, a in enumerate([a for a in graph.constructs if a["kind"] == "ASSIGNMENT"], 1)
    ]
    debug = SimpleNamespace(
        config=config,
        graph=graph,
        aliases=aliases,
        observed_failure_time_fs=8000000,
        ranking_suite={"R5": pool},
        checker_analysis={
            "expected": 3,
            "actual": 1,
            "xor_mask": 1 if mutation == "mask" else 2,
            "anchors": [{"signal": "queue.delivered", "basis": "checker predicate", "wrong_bits": 2}],
        },
        challenge={"inputs": ["source/queue.sv"]},
        failure={"event_id": "ev"},
        store=EvidenceStore(tmp_path),
    )
    o = Observation(debug, wave, {}, {"transport": "spec"})
    o.transport()
    assert bool(o.events) == expected
    if expected:
        assert o.events[0]["slot"] == 0 and o.events[0]["trace_time_fs"] == 4000000
        for sample in o.events[0]["samples"]:
            assert debug.store.resolve(sample["id"])["path"] == "trace.vcd"
