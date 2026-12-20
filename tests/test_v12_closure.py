import pytest
from tools.v12.evaluate import semantic_gate
from tools.v12.plan import qualify, pair, make_plan
from tools.v12.replay import SessionEvidenceIndex
from tools.v12.contracts import parse, enabled


@pytest.mark.parametrize("end,deliveries,expected",[(200,[False,True,False],(True,True)),(201,[True,False,False],(False,True)),(200,[False,False,True],(True,False))])
def test_semantic_gate(end,deliveries,expected):
    assert tuple(semantic_gate(end,deliveries).values())==expected


def receipt(**updates):
    return {"fixture":True,"session_id":"C","model_identifier":"gpt-6.2-sol","reasoning_effort":"medium","status":"PASS","model_attempted":True,
            "independent_execution":"PASS","isolation":{"status":"PASS"},"artifact_integrity":"PASS","review":"PASS","independent_regression":"PASS","citation":"PASS",
            "candidate_sha256":"hash","validated_sha256":"hash","input_tokens":480000,"output_tokens":20000,"cached_input_tokens":0,"tool_calls":50,"simulation_count":2,
            "end_to_end_wall_seconds":600,"stages":[{"status":"PASS"}],"repair_status":"PATCH_SUBMITTED","submitted_status":"PATCH_SUBMITTED","authorization_id":"fixture-new","packet_sha256":"public",**updates}


@pytest.mark.parametrize("change",[{"output_tokens":20001},{"tool_calls":51},{"simulation_count":3},{"end_to_end_wall_seconds":600.01},{"cached_input_tokens":480001},{"input_tokens":None},{"session_id":"UNKNOWN"},{"independent_regression":"NOT_RUN"},{"validated_sha256":"wrong"},{"isolation":{"status":"FAIL"}},{"model_identifier":"other"},{"model_attempted":False},{"fixture":False}])
def test_qualification_boundaries(change):
    assert qualify(receipt(),500000,fixture=True)
    assert not qualify(receipt(**change),500000,fixture=True)
    assert not qualify(receipt(),500000) # fixture cannot be treated as real


@pytest.mark.parametrize("change",[{"session_id":"C"},{"authorization_id":"old"},{"authorization_expired":True},{"early_stopped":True},{"packet_sha256":"wrong"},{"input_tokens":360001,"cached_input_tokens":0}])
def test_pair_rejects_invalid(change):
    a=receipt(); b=receipt(session_id="D",input_tokens=360000,output_tokens=10000,tool_calls=30,end_to_end_wall_seconds=500)
    assert pair(a,b,500000,fixture=True)
    assert not pair(a,{**b,**change},500000,fixture=True)


def test_zero_uncached_denominator():
    assert not pair(receipt(cached_input_tokens=480000),receipt(session_id="D",input_tokens=0,output_tokens=0),500000,fixture=True)


def test_plan_only_counts():
    p=make_plan({"task03":1089423,"task02":2884535,"task06":770684},offline_pass=False,common_client="V11_REUSE",generation_sha256="a",verification_sha256="b")
    assert p["sessions_planned"]==54 and p["first_pair_reserve"]==2178846 and p["sessions_authorized"]==0 and not p["launch_available"]
    assert p["status"]=="BLOCKED_OFFLINE_GATE"


@pytest.mark.parametrize("lo,hi,cap",[(a,b,c) for a,b in ((1,1),(1,3),(2,4),(3,5),(1,6)) for c in (500,800,1000,1600)])
def test_index_trajectories(lo,hi,cap):
    index=SessionEvidenceIndex("session","v1")
    page={"status":"PASS","text":"E1 requested source/a.sv:2-4\n2: 世界\n3: x\n4: y\n"}
    index.register(page,session_id="session",source_version="v1")
    ranges=[{"path":"source/a.sv","start_line":lo,"end_line":hi}]
    fresh,hint,limit=index.plan(ranges,cap)
    covered={n for r in fresh for n in range(r["start_line"],r["end_line"]+1)}
    if hint:covered.update(range(2,5))
    assert set(range(lo,hi+1))<=covered and len(hint.encode())+limit==cap
    assert index.plan(ranges,cap,full_read=True)==(ranges,"",cap)
    with pytest.raises(ValueError):index.register(page,session_id="foreign",source_version="v1")
    with pytest.raises(ValueError):index.register(page,session_id="session",source_version="v2")


def test_contract_no_fallback_on_permission_and_conflict():
    assert any(enabled(r) for r in parse("Drain all accepted reads before completion."))
    assert not any(enabled(r) for r in parse("The unit may complete while reads remain outstanding."))
    assert not any(enabled(r) for r in parse("The unit must drain all accepted reads before completion. The unit must complete while reads remain outstanding."))


@pytest.mark.parametrize("defect",["schema","missing_task","duplicate_task","code_mismatch","tampered_file","path_escape","unsealed"])
def test_r13_seal_negative_fixtures(tmp_path,defect):
    import json
    from runtime.phase16 import digest
    from tools.v12.phase23 import implementation,verify,ROOT
    names=[f"synthetic_{i}" for i in range(6)]
    for name in names:(tmp_path/(name+".json")).write_text('{}')
    seal={"schema":"phase23-v12","stage":"generate","tasks":names,"implementation":implementation(),
          "protocol_sha256":digest(ROOT/"configs/v1.2/closure-protocol.json"),"sha256":{n+".json":digest(tmp_path/(n+".json")) for n in names}}
    if defect=="schema":seal["schema"]="fixture"
    elif defect=="missing_task":seal["tasks"]=names[:-1]
    elif defect=="duplicate_task":seal["tasks"][0]=names[1]
    elif defect=="code_mismatch":seal["implementation"]={}
    elif defect=="tampered_file":(tmp_path/(names[0]+".json")).write_text('{"changed":true}')
    elif defect=="path_escape":seal["tasks"][0]="../escaped"; seal["sha256"]={n+".json":"bad" for n in seal["tasks"]}
    if defect!="unsealed":(tmp_path/"freeze.json").write_text(json.dumps(seal))
    with pytest.raises((ValueError,FileNotFoundError)):verify(tmp_path,"generate")
