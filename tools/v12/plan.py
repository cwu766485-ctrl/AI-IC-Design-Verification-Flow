"""Read-only plan and receipt qualification helpers. No launch or authorization API."""
from math import isfinite
from runtime.phase17 import trial_gate


LIMITS={"tool_calls":50,"simulation_count":2,"end_to_end_wall_seconds":600}


def qualify(receipt, token_limit, *, fixture=False):
    if bool(receipt.get("fixture")) != fixture:
        return False
    if not receipt.get("session_id") or receipt["session_id"]=="UNKNOWN" or receipt.get("model_identifier")!="gpt-6.2-sol" or receipt.get("reasoning_effort")!="medium":
        return False
    for field in ("input_tokens","output_tokens","cached_input_tokens","tool_calls","simulation_count"):
        if type(receipt.get(field)) is not int or receipt[field]<0: return False
    wall=receipt.get("end_to_end_wall_seconds")
    if type(wall) not in (int,float) or not isfinite(wall) or wall<0: return False
    if receipt["cached_input_tokens"]>receipt["input_tokens"] or receipt["input_tokens"]+receipt["output_tokens"]>token_limit: return False
    if any(receipt[k]>v for k,v in LIMITS.items()):return False
    return (receipt.get("status")=="PASS" and receipt.get("model_attempted") is True and receipt.get("independent_execution")=="PASS" and
            receipt.get("isolation",{}).get("status")=="PASS" and receipt.get("artifact_integrity")=="PASS" and not receipt.get("budget_violation") and
            receipt.get("review")=="PASS" and receipt.get("independent_regression")=="PASS" and receipt.get("citation")=="PASS" and
            bool(receipt.get("candidate_sha256")) and receipt.get("candidate_sha256")==receipt.get("validated_sha256").strip() if isinstance(receipt.get("validated_sha256"),str) else False)


def pair(control,hardware,limit,*,fixture=False):
    if not all(qualify(r,limit,fixture=fixture) for r in (control,hardware)) or control["session_id"]==hardware["session_id"]:
        return False
    if control.get("authorization_id")!=hardware.get("authorization_id") or not control.get("authorization_id") or control.get("authorization_expired") or hardware.get("authorization_expired"):
        return False
    if control.get("early_stopped") or hardware.get("early_stopped") or control.get("packet_sha256")!=hardware.get("packet_sha256") or not control.get("packet_sha256"):
        return False
    ua=control["input_tokens"]-control["cached_input_tokens"];ub=hardware["input_tokens"]-hardware["cached_input_tokens"]
    if ua<=0 or 4*ub>3*ua or 5*hardware["input_tokens"]>4*control["input_tokens"]:
        return False
    return trial_gate(control,hardware)[0]


def make_plan(reserves, *, offline_pass, common_client, generation_sha256, verification_sha256):
    dev=("task03","task02","task06")
    stages=[]
    for stage,arms,limit in (("25.1",("C","D"),500000),("25.2",("A","D"),500000),("25.3",("B","D"),500000),
                             ("25.4",("C","D"),100000),("25.5",("C","D"),250000),("25.6",("C","D"),1000000)):
        stages.append({"stage":stage,"arms":arms,"tasks":dev,"token_qualification":limit,"sessions":6,"reserve":2*sum(reserves[t] for t in dev),"status":"NOT_RUN"})
    peak=max(reserves.values());stages.append({"stage":"26.1","arms":["A","D"],"sealed_tasks":9,"token_qualification":500000,"sessions":18,"reserve":18*peak,"status":"NOT_RUN"})
    return {"schema":"v12-plan-only","plan_only":True,"launch_available":False,"status":"WAITING_BUDGET_APPROVAL" if offline_pass else "BLOCKED_OFFLINE_GATE","approved_tokens":0,"sessions_authorized":0,"actual_sessions":0,"heldout_opened":0,"model":"gpt-6.2-sol","effort":"medium","client":common_client,"first_pair_reserve":2*reserves["task03"],
            "development_reserve":sum(x["reserve"] for x in stages[:-1]),"full_reserve":sum(x["reserve"] for x in stages),"sessions_planned":sum(x["sessions"] for x in stages),"stages":stages,"generation_sha256":generation_sha256,"verification_sha256":verification_sha256,
            "preflight":"BLOCKED_OFFLINE_GATE" if not offline_pass else "NOT_RUN","qualification":"post-session soft Token qualification; stop after any failed pair; new authorization required"}
