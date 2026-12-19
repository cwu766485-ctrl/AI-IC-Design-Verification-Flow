"""Regression coverage for the fifth-round public evidence kernel."""
from types import SimpleNamespace
import pytest

from runtime.evidence.checker_trace import comparison_values, integer
from runtime.evidence.transaction_trace import identity, trace_transaction
from runtime.localization.contrast_ranking import rerank
from runtime.localization.transaction_contrast import handshake_windows, POLICY
from runtime.phase17 import offline_gate


@pytest.mark.parametrize("actual,expected",[
    ("0x1x",(16,None,None)),("0x1_z",(16,None,None)),("0x1_0",(16,16,0)),
    ("0x10junk",(16,None,None)),("0x11",(16,17,1)),
])
def test_full_four_state_token(actual,expected):
    assert comparison_values("expected=0x10 actual="+actual,"","")==expected


def test_width_mask_and_repeated_fields():
    assert integer("4'h11")==1
    assert integer("4'hx")==None
    assert comparison_values("expected=0x101 actual=0x000 (strb 01)","","")== (257,0,1)
    assert comparison_values("expected=0x10 actual=0x10 actual=0x11","","")[2] is None
    assert "opcode" not in identity("op=0x1x")


def test_lifecycle_no_inferred_identity():
    def ev(i,tag,msg):
        return {"start_line":i,"tag":tag,"message":msg,"event_id":str(i),"time_ns":i}
    history=[ev(1,"LAUNCH","op=0xa txn_id=1"),ev(2,"LAUNCH","op=0xa txn_id=2"),
             ev(3,"DONE","txn_id=2")]
    failure=ev(4,"ERROR","timeout op=0xa")
    result=trace_transaction(history,failure)
    assert result["identity"]=={"opcode":"0xa"}
    assert result["inferred_identity"]["id"]=="1"
    assert result["status"]!="MATCHED_ID"
    assert trace_transaction(history[:2],failure)["status"]=="AMBIGUOUS_IDENTITY"
    assert trace_transaction(history,ev(4,"ERROR","timeout op=0xa txn_id=1"))["status"]=="MATCHED_ID"
    assert trace_transaction(history,ev(4,"ERROR","timeout op=0xa txn_id=2"))["status"]=="NO_MATCHED_LAUNCH"


def test_stall_witnesses_exclude_idle_reset_unknown():
    samples={1:("1","0","01","1"),2:("1","1","01","1"),
             3:("1","0","01","1"),4:("1","1","01","0"),
             5:("1","0","01","1"),6:("1","1","0x","1"),
             7:("1","0","01","1"),8:("1","1","10","1"),
             9:("0","1","00","1")}
    wave=SimpleNamespace(value=lambda name,time,before: samples[time][["v","r","d","rst"].index(name)])
    clocks=SimpleNamespace(edges={"clk":list(samples)},uncertain={})
    contract={"domain":"clk","valid":"v","ready":"r","payload":["d"],"reset":"rst","reset_active":"0"}
    windows=handshake_windows(wave,clocks,contract,None)
    assert [(w["start"],w["end"],w["outcome"]) for w in windows]==[(1,2,"PASS_PUBLIC"),(7,8,"FAIL_PUBLIC")]


def test_kernel_keeps_entire_tie_and_exact_fallback():
    rows=[{"path":"x.sv","start_line":i,"end_line":i,"rank":i} for i in range(1,10)]
    suite={"R5":rows,"single_temporal":rows}
    witnesses=[{"uid":"f","outcome":"FAIL_PUBLIC","validated":True,"obligation":"o","context":"c","evidence_id":"e"}]
    def event(row):
        return {**row,"role":"WRITE","failure_id":"f","evidence_id":"r","local_contract_ref":"c",
                "preconditions_proved":True,"local_violation":True,"occurrence":{"f":True},
                **{k:True for k in ("binding_ok","timing_ok","known","path_ok","epoch_ok","obligation_ok")}}
    result=rerank(suite,witnesses,[event(rows[-1])])
    assert result["order"][0]==("x.sv",9,9)
    result=rerank(suite,witnesses,[event(r) for r in rows[3:]])
    assert result["same_as_base"] and len(result["eligible"])==6


def test_new_gate():
    row={"top_5":False,"reciprocal_rank":0.1,"relevant_rtl_recall":0.8}
    summary={"candidate_policy":POLICY,"heldout_evaluated":0,"tasks":[
        {"task":f"task{i:02}","methods":{"R11":row},"compression":{"compression_ratio":0.99},
         "citation_failures":0} for i in range(1,7)]}
    assert not offline_gate(summary)["top5"]


def test_local_update_actual_elaboration_and_wave(tmp_path):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.waveform.vcd_reader import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.waveform.observability import inspect_contracts
    from runtime.localization.temporal_slice import TemporalSlicer
    from runtime.localization.transaction_contrast import contrast_suite
    from runtime.evidence.evidence_store import EvidenceStore

    source=tmp_path/"source"
    source.mkdir()
    (source/"counter.sv").write_text("module counter(input logic clk,en, output logic [1:0] q);\nalways_ff @(posedge clk) if(en) q <= q + 2;\nendmodule\n")
    (tmp_path/"public_spec.md").write_text("On each enabled positive edge increment q by one.\n")
    manifest=CompileManifest.from_vcs(source,["vcs","counter.sv"],"counter",rtl_files=["counter.sv"])
    driver,comp,report=compile_rtl(source,manifest)
    assert report["errors"]==0
    graph=build(comp,driver.sourceManager,source)
    vcd=tmp_path/"wave.vcd"
    vcd.write_text("""$timescale 1 ns $end
$scope module counter $end
$var wire 1 ! clk $end
$var wire 1 " en $end
$var wire 2 # q [1:0] $end
$upscope $end
$enddefinitions $end
#0
0!
1"
b00 #
#5
1!
b10 #
#10
0!
#15
1!
b00 #
""")
    wave=read_vcd(vcd)
    clocks=ClockMapper(wave,{"clk":{"signal":"counter.clk"}})
    contract={"kind":"update","domain":"clk","signal":"counter.q","enable":"counter.en","delta":1,
              "evidence":{"path":"public_spec.md","start_line":1,"end_line":1}}
    _,violations,_=inspect_contracts(wave,clocks,[],[contract],15_000_000)
    assignment=next(a for a in graph.constructs if a["kind"]=="ASSIGNMENT")
    row={**assignment["source"],"rank":1,"score":0.2}
    other={"path":"counter.sv","start_line":1,"end_line":1,"rank":1,"score":0.5}
    rank=[other,{**row,"rank":2}]
    debug=SimpleNamespace(wave=wave,clocks=clocks,graph=graph,aliases={},slicer=TemporalSlicer(graph,wave,clocks),
       config={"compile":{"rtl_files":["counter.sv"]},"waveform":{"path":"wave.vcd","domains":{"clk":{"signal":"counter.clk"}}},
               "anomaly_contracts":[contract]},
       observed_failure_time_fs=15_000_000,contract_violations=violations,
       ranking_suite={"R5":rank,"single_temporal":rank},failure={"event_id":"EVT_1"},
       store=EvidenceStore(tmp_path,[],{}))
    result=contrast_suite(debug,{"anchors":[{"signal":"counter.q","basis":"checker predicate"}]})
    assert result["R11"][0]["start_line"]==2
    assert debug.contrast_audit["R11"]["eligible"][0]["tier"]=="LOCAL"
    assert debug.contrast_audit["R11"]["prefix_size"]==1
    assert result["R11_contrast"]==rank


def test_contrast_from_elaborated_stall_guard(tmp_path):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.waveform.vcd_reader import read_vcd
    from runtime.waveform.clock_mapper import ClockMapper
    from runtime.localization.temporal_slice import TemporalSlicer
    from runtime.localization.transaction_contrast import contrast_suite
    from runtime.evidence.evidence_store import EvidenceStore
    src=tmp_path/"source"
    src.mkdir()
    (src/"stream.sv").write_text("module stream(input logic clk, en, output logic data);\nalways_ff @(posedge clk) if(en) data <= ~data;\nendmodule\n")
    (tmp_path/"public_spec.md").write_text("Payload shall remain stable during a stalled transfer.\n")
    manifest=CompileManifest.from_vcs(src,["vcs","stream.sv"],"stream",rtl_files=["stream.sv"])
    driver,comp,report=compile_rtl(src,manifest)
    assert report["errors"]==0
    graph=build(comp,driver.sourceManager,src)
    path=tmp_path/"wave.vcd"
    path.write_text("""$timescale 1 ns $end
$scope module stream $end
$var wire 1 ! clk $end
$var wire 1 " en $end
$var wire 1 # data $end
$var wire 1 $ valid $end
$var wire 1 % ready $end
$upscope $end
$enddefinitions $end
#0
0!
0"
0#
1$
0%
#5
1!
#10
0!
1%
#15
1!
#20
0!
0%
#25
1!
#30
0!
1%
#35
1!
#40
0!
0%
1"
#45
1!
1#
#50
0!
1%
#55
1!
""")
    wave=read_vcd(path)
    clocks=ClockMapper(wave,{"clk":{"signal":"stream.clk"}})
    contract={"kind":"handshake","domain":"clk","valid":"stream.valid","ready":"stream.ready","payload":["stream.data"]}
    assignment=next(a for a in graph.constructs if a["kind"]=="ASSIGNMENT")
    row={**assignment["source"],"rank":2,"score":0.1}
    rank=[{"path":"stream.sv","start_line":1,"end_line":1,"rank":1,"score":0.9},row]
    store=EvidenceStore(tmp_path,[],{})
    ref=store.add_span("public_spec.md",1,1)
    debug=SimpleNamespace(wave=wave,clocks=clocks,graph=graph,aliases={},slicer=TemporalSlicer(graph,wave,clocks),
        config={"waveform":{"domains":{"clk":{"signal":"stream.clk"}},"contracts":[contract]}},
        observed_failure_time_fs=55_000_000,ranking_suite={"R5":rank,"single_temporal":rank},
        failure={"event_id":"EVT_1"},store=store)
    result=contrast_suite(debug,{"anchors":[{"signal":"stream.data","basis":"checker predicate","evidence_id":ref}]})
    assert result["R11"][0]["start_line"]==2
    eligible=debug.contrast_audit["R11"]["eligible"]
    assert eligible[0]["tier"]=="CONTRAST" and eligible[0]["ochiai"]==1
    assert debug.contrast_audit["R11"]["pass_count"]==2


def test_unknown_schema_cannot_fall_back_to_r5(tmp_path):
    import json
    from runtime.phase17 import make_plan, sha
    catalog=tmp_path/"catalog.json"
    history=tmp_path/"history.json"
    phase9=tmp_path/"phase9.json"
    offline=tmp_path/"summary.json"
    catalog.write_text("[]")
    history.write_text('{"rows":[]}')
    phase9.write_text('{"rows":[]}')
    offline.write_text('{"schema":"future_unknown"}')
    (tmp_path/"freeze.json").write_text(json.dumps({"sha256":{"summary.json":sha(offline)}}))
    with pytest.raises(ValueError,match="unknown offline schema"):
        make_plan(catalog,history,offline,phase9)
