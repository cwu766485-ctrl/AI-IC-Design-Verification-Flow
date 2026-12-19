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
