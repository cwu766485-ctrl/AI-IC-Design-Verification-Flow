"""Fourth-round regression tests for public evidence and fixed-pool ranking."""
from types import SimpleNamespace

import pytest

from runtime.evidence.checker_trace import comparison_values, checker_trace
from runtime.evidence.transaction_trace import trace_transaction
from runtime.localization.advanced_ranking import fuse, hierarchical, anomaly_rows
from runtime.localization.evidence_guided import mux_hypothesis, POLICY
from runtime.localization.ranking_forensics import key
from runtime.waveform.observability import projection_requirements, inspect_contracts
from runtime.waveform.clock_mapper import ClockMapper
from runtime.waveform.vcd_reader import read_vcd
from runtime.evidence.evidence_store import EvidenceStore


def test_contract_projection_and_observability(tmp_path):
    path=tmp_path/"wave.vcd"
    path.write_text("""$timescale 1 ns $end
$scope module top $end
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
#10
0!
#15
1!
#20
0!
#25
1!
""")
    config={"aliases":{"rtl.q":"top.q","rtl.en":"top.en"},
            "waveform":{"domains":{"clk":{"signal":"top.clk"}}},
            "anomaly_contracts":[{"kind":"update","domain":"clk","signal":"rtl.q","enable":"rtl.en","delta":1}]}
    names,domains,protocols,contracts=projection_requirements(config)
    assert set(names)=={"top.clk","top.en","top.q"}
    wave=read_vcd(path,signals=names)
    clocks=ClockMapper(wave,domains)
    assert inspect_contracts(None,None,[],contracts,None)[0][0]["status"]=="NO_WAVEFORM"
    assert inspect_contracts(wave,clocks,[],[],None)[0][0]["status"]=="NO_CONTRACT"
    assert inspect_contracts(wave,clocks,[],contracts,5_000_000)[0][0]["status"]=="NO_VALID_SAMPLE"
    reports,events,_=inspect_contracts(wave,clocks,[],contracts,None)
    assert reports[0]["status"]=="VIOLATION" and events[0]["time_fs"]==15_000_000
    reports,_,_=inspect_contracts(wave,clocks,[],[{**contracts[0],"delta":0}],None)
    assert reports[0]["status"]=="PASS"
    reports,_,_=inspect_contracts(wave,clocks,[],[{**contracts[0],"enable":"top.missing"}],None)
    assert reports[0]["status"]=="MISSING_SIGNAL"
    missing=ClockMapper(wave,{"clk":{"signal":"not_captured"}},allow_missing=True)
    assert inspect_contracts(wave,missing,[],contracts,None)[0][0]["status"]=="UNKNOWN_CLOCK"


def test_fusion_preserves_direct_evidence():
    rows=[{"path":"a.sv","start_line":i,"end_line":i,"score":1/i} for i in (1,2)]
    pool={key(row):row for row in rows}
    anomaly=[{**rows[0],"ranking_features":{"evidence_status":"OBSERVED","direct":1.0,"first_anomaly_fs":10}},rows[1]]
    fused=fuse(pool,[rows,anomaly])
    groups={key(row):[] for row in rows}
    ranked=hierarchical(pool,fused,groups)
    assert ranked[0]["ranking_features"]["direct"]==1
    assert ranked[0]["ranking_features"]["first_anomaly_fs"]==10


def test_anomaly_time_must_come_from_same_seed():
    row={"path":"a.sv","start_line":1,"end_line":1,"score":0.2,"signals":["top.x"],
         "seed_indices":[0,1],"features":{"confidence":1},"first_observed_time_fs":50}
    pool={key(row):row}
    events=[{"signal":"top.x","signals":["top.x"],"time_fs":100,"type":"VIOLATION"}]
    locations=[{"locations":[{**row,"last_time_fs":50,"first_time_fs":40}]},
               {"locations":[{**row,"last_time_fs":190,"first_time_fs":180}]}]
    result=anomaly_rows(pool,[row],events,locations,[{"signal":"top.x","time_fs":200},{"signal":"top.y","time_fs":200}])
    assert result[0]["ranking_features"]["distance_fs"] is None
    assert result[0]["ranking_features"]["temporal_distance"]==0


def test_checker_wrong_bits_exact_binding(tmp_path):
    source=tmp_path/"tb.sv"
    source.write_text("""module tb;
wire [15:0] observed;
dut_top dut(.value(observed));
initial begin
if (observed !== (16'h1350+i)) $fatal(1,"index=%0d observed=%h",i,observed);
end
endmodule
""")
    debug=SimpleNamespace(failure={"source":"tb.sv","line":5,"event_id":"EVT_1","message":"index=0 observed=1351"},
                          challenge={"inputs":{"tb.sv":"sealed"}},store=EvidenceStore(tmp_path,[],{}),
                          graph=SimpleNamespace(nodes={"dut_top.value":{"direction":"Out","width":16}}),
                          config={"compile":{"rtl_files":[]}},observed_failure_time_fs=100)
    result=checker_trace(debug)
    assert result["xor_mask"]==1
    assert result["anchors"][0]["wrong_bits"]==1
    assert result["anchors"][0]["signal"]=="dut_top.value"
    assert comparison_values("act=0 expected 0x10","","")== (None,None,None)


def test_transaction_last_observation_is_not_missing_stage_proof():
    events=[{"message":"op=0x2 eng=1","tag":"TX_LAUNCH","start_line":1,"event_id":"E1","time_ns":1},
            {"message":"op=0x2 engine 1","tag":"TX_DONE","start_line":2,"event_id":"E2","time_ns":2},
            {"message":"op=0x2 eng=1","tag":"TX_LAUNCH","start_line":3,"event_id":"E3","time_ns":3}]
    failure={"message":"op 0x2 did not finish","start_line":4,"event_id":"E4"}
    result=trace_transaction(events,failure)
    assert result["observations"]==[{"stage":"LAUNCH","event_id":"E3","time_ns":3}]
    assert result["next_stage_status"]=="UNKNOWN"


@pytest.mark.parametrize("values,expected",[
    (("0","11000","10000","10000",24),True),
    (("x","11000","10000","10000",24),False),
    (("0","11000","10000","10001",24),False),
    (("0","11000","10000","10000",16),False)])
def test_local_counterfactual(values,expected):
    assert mux_hypothesis(*values)==expected


def test_r10_policy_gate():
    from runtime.phase17 import offline_gate
    good={"top_5":True,"reciprocal_rank":0.5,"relevant_rtl_recall":0.8}
    poor={**good,"top_5":False,"reciprocal_rank":0.1}
    summary={"candidate_policy":POLICY,"heldout_evaluated":0,"tasks":[
        {"task":f"task{i:02}","methods":{"R5":good,"R10":poor},"compression":{"compression_ratio":0.99},
         "citation_failures":0} for i in range(1,7)]}
    assert not offline_gate(summary)["mrr"]
    assert all(offline_gate(summary,"R5").values())


def test_mux_counterfactual_elaborated_rtl_and_wave(tmp_path):
    pytest.importorskip("pyslang")
    from runtime.hardware.compile_manifest import CompileManifest
    from runtime.hardware.rtl_ast import compile_rtl
    from runtime.hardware.signal_dependency import build
    from runtime.localization.temporal_slice import TemporalSlicer
    from runtime.localization.evidence_guided import counterfactual
    source=tmp_path/"source"
    source.mkdir()
    (source/"mux.sv").write_text("module mux(input logic sel, input logic [4:0] a,b, output logic [4:0] result);\nassign result = sel ? a : b;\nendmodule\n")
    manifest=CompileManifest.from_vcs(source,["vcs","mux.sv"],"mux",rtl_files=["mux.sv"])
    driver,comp,report=compile_rtl(source,manifest)
    assert report["errors"]==0
    graph=build(comp,driver.sourceManager,source)
    wavefile=tmp_path/"wave.vcd"
    wavefile.write_text("""$timescale 1 ns $end
$scope module mux $end
$var wire 1 ! sel $end
$var wire 5 " a [4:0] $end
$var wire 5 # b [4:0] $end
$var wire 5 $ result [4:0] $end
$upscope $end
$enddefinitions $end
#0
0!
b11000 "
b10000 #
b10000 $
#5
""")
    wave=read_vcd(wavefile)
    debug=SimpleNamespace(wave=wave,graph=graph,slicer=TemporalSlicer(graph,wave),
                          challenge={"inputs":{"source/mux.sv":"sealed"}},
                          store=EvidenceStore(tmp_path,[],{}))
    observed=counterfactual(debug,[{"signal":"mux.result","time_fs":5_000_000}],
                            {"expected":24,"actual":16,"event_id":"EVT_1"})
    assert len(observed)==1
    assert observed[0]["selector"]=="mux.sel"
    assert observed[0]["status"]=="LOCAL_HYPOTHESIS"
    assert debug.store.resolve(observed[0]["evidence_id"])["start_line"]==2


def test_public_opcode_mask_and_vector_binding(tmp_path):
    from runtime.evidence.transaction_trace import masked_checker_anchors
    (tmp_path/"bench.sv").write_text("""module bench;
dut_top u ();
assign iface.flags = {u.first, u.second};
function automatic bit [1:0] field_mask(bit [7:0] code);
if (code == 8'h10) return 2'b10;
return 2'b01;
endfunction
endmodule
""")
    graph=SimpleNamespace(nodes={"dut_top.first":{"direction":"Out","width":1},
                                 "dut_top.second":{"direction":"Out","width":1}})
    debug=SimpleNamespace(challenge={"inputs":{"bench.sv":"sealed"}},config={"compile":{"rtl_files":[]}},
                          graph=graph,store=EvidenceStore(tmp_path,[],{}),observed_failure_time_fs=100)
    checker={"guard_expressions":["|(vif.flags & field_mask(it.op))"],"event_id":"E1","evidence_id":"S1"}
    result=masked_checker_anchors(debug,checker,{"identity":{"opcode":"0x10"}})
    assert [row["signal"] for row in result]==["dut_top.first"]
    assert result[0]["binding_evidence_id"] in debug.store.references
    assert result[0]["mask_evidence_id"] in debug.store.references
