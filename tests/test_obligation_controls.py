"""Small sampled toy graphs for the non-FIFO R12 observation rules."""
from collections import defaultdict
from types import SimpleNamespace

import pytest

from runtime.localization.obligation_trace import Observation, key


def span(line):
    return {"path": "toy.sv", "start_line": line, "end_line": line}


def toy(values, after):
    """Five clock edges. Each tuple gives pre-edge values, after holds NBA samples."""
    obs = object.__new__(Observation)
    obs.at = 5
    obs.clocks = SimpleNamespace(domains={"sys"}, edges={"sys": range(1, 6)}, uncertain={})
    obs.groups = {"unit": {name: name for name in values}}
    obs.check = {"actual": 7, "evidence_id": "checker"}
    obs.events = []
    obs.refs = {family: "spec" for family in ("startup", "command", "drain", "residency")}
    obs.pool = {key(span(i)) for i in range(1, 5)}
    obs.debug = SimpleNamespace(
        aliases=obs.groups["unit"], config={"waveform": {"path": "toy.vcd"}},
        failure={"event_id": "failure", "message": "mode=1 [0x9]=7"},
        store=SimpleNamespace(register_reference=lambda ref: "sample"),
    )
    obs.wave = SimpleNamespace(
        sha256="synthetic", citation=lambda n, t, before: (t, t), signals=set(values),
    )
    obs.s = SimpleNamespace(
        graph=SimpleNamespace(nodes=defaultdict(dict)), assignments=defaultdict(list),
        incoming=defaultdict(list), assignment_active=lambda a, t: t == a["edge"],
        trigger=lambda a, t, before: (a["edge"], "sys", None, True),
    )
    obs.source_text = lambda a: a["text"]
    obs.val = lambda n, t, before=True: values[n][t - 1] if before else after.get((n, t))
    return obs


def guard(name):
    return {"reads": [(name, None)], "polarity": True, "expression": {"signal": name}, "source": span(3)}


def driver(edge, src, predicate):
    return {"nonblocking": True, "edge": edge, "reads": [(src, None)],
            "guards": [guard(predicate)], "source": span(1)}


@pytest.mark.parametrize("child_reset, accepted, expected", [(0, 1, 1), (1, 1, 0), (0, None, 0)])
def test_ready_forwarded_while_child_in_reset(child_reset, accepted, expected):
    obs = toy(dict(reset_n=[0, 1, 1, 1, 1], valid=[0, 0, 0, 0, accepted], ready=[1] * 5,
                   child_ready=[1] * 5, child_rst_n=[child_reset] * 5, state=[0] * 5), {})
    obs.reverse = obs.debug.aliases
    obs.protocols = [dict(kind="handshake", domain="sys", reset="reset_n", valid="valid", ready="ready")]
    obs.check["anchors"] = [{"signal": "ready", "basis": "checker predicate"}]
    obs.s.incoming["ready"] = [dict(kind="PORT", source="child_ready", location=span(2))]
    obs.s.assignments["child_ready"] = [({"reads": [("state", None)]}, None)]
    reset = driver(5, "zero", "child_rst_n")
    reset["clocks"] = [{"signal": "child_rst_n", "edge": "NegEdge"}]
    obs.s.assignments["state"] = [(reset, None)]
    obs.startup()
    assert len(obs.events) == expected
    if expected:
        assert obs.events[0]["start_line"] == 2 and obs.events[0]["trace_time_fs"] == 5


def transaction(**signals):
    return dict(start=[1, 0, 0, 0, 0], busy=[0, 1, 1, 1, 0], done=[0, 0, 0, 0, 1],
                state=[0, 0, 1, 1, 0], next_state=[1] * 5, **signals)


@pytest.mark.parametrize("address, mode, count", [(9, 0, 2), (8, 0, 0), (9, 1, 0), (9, None, 0)])
def test_command_binds_decoder_to_acknowledged_write(address, mode, count):
    values = transaction(
        mode=[1, mode, 0, 0, 0], decode=[0, int(mode == 0), 1, 1, 1],
        bus_valid=[0, 0, 1, 0, 0], bus_write=[1] * 5, bus_ready=[1] * 5,
        bus_addr=[address] * 5, bus_wdata=[7] * 5,
    )
    values["unit.ZERO"] = [0] * 5
    obs = toy(values, {("done", 4): 1, ("state", 2): 1})
    obs.s.graph.nodes["state"]["fsm_candidate"] = True
    obs.s.graph.nodes["mode"]["direction"] = "In"
    obs.s.graph.nodes["decode"] = dict(source=span(4), text="wire decode = (mode == ZERO);")
    obs.s.assignments["state"] = [(driver(2, "next_state", "decode"), None)]
    obs.s.incoming["bus_valid"] = [{"source": "state"}]
    obs.command()
    assert len(obs.events) == count
    if count:
        assert [event["signal"] for event in obs.events] == ["decode", "state"]
        assert obs.events[0]["launch_fs"] < obs.events[0]["trace_time_fs"] < obs.events[0]["write_fs"]


@pytest.mark.parametrize("reply, count", [(0, 3), (1, 0), (None, 0)])
def test_drain_must_exclude_response_through_checker_edge(reply, count):
    values = transaction(bus_valid=[0, 1, 0, 0, 0], bus_ready=[1] * 5, bus_write=[0] * 5,
                         bus_fault=[0, 1, 0, 0, 0], bus_rsp_valid=[0, 0, 0, 0, reply])
    obs = toy(values, {("done", 4): 1, ("state", 2): 1})
    obs.s.graph.nodes["state"]["fsm_candidate"] = True
    advance = driver(2, "next_state", "bus_fault")
    advance["guards"].append(guard("bus_ready"))
    obs.s.assignments["state"] = [(advance, None)]
    finish = dict(driver(4, "one", "state"), source=span(2), text="done <= 1'b1;")
    obs.s.assignments["done"] = [(finish, None)]
    obs.drain()
    assert len(obs.events) == count
    if count:
        assert [e["signal"] for e in obs.events] == ["state", "done", "bus_fault"]
        assert all(e["unreturned_through_fs"] == 5 for e in obs.events)


@pytest.mark.parametrize("select, store_addr, count", [(1, 4, 2), (0, 4, 0), (1, 3, 0)])
def test_residency_requires_selected_way_and_same_line_store(select, store_addr, count):
    values = dict(
        fill_way=[0, 0, 1, 1, 1], fill_valid=[0, 0, 0, 1, 1], fill_ready=[0] * 5,
        fill_line_addr=[4] * 5, lookup_hit=[1] * 5, lookup_way=[0] * 5, lookup_addr=[4] * 5,
        req_valid=[0, 0, 1, 0, 0], req_ready=[1] * 5, req_write=[1] * 5, req_addr=[store_addr] * 5,
        choose=[select] * 5, other=[1] * 5, saved=[0, 0, 1, 1, 1], replacement=[1] * 5, evict=[0] * 5,
    )
    obs = toy(values, {("saved", 2): 1})
    obs.wave.transitions = lambda n, end_fs: [(2, "1")] if n == "saved" else [(1, "1")]
    mux = dict(sequential=False, guards=[], reads=[("saved", None), ("other", None)], source=span(2),
               text="fill_way = choose ? saved : other;")
    capture = dict(driver(2, "replacement", "evict"), text="saved <= replacement;")
    capture["guards"][0]["polarity"] = False
    obs.s.assignments["fill_way"] = [(mux, None)]
    obs.s.assignments["saved"] = [(capture, None)]
    obs.s.incoming["evict"] = [{"source": "lookup_hit"}]
    obs.residency()
    assert len(obs.events) == count
    if count:
        assert obs.events[0]["stall_edges"] == 2 and obs.events[0]["accept_fs"] == 3
        assert obs.events[0]["basis"] == "blocking explanation"
