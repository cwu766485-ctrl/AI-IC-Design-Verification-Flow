"""Read-only V1.2 layer verdict and blocked, plan-only registration."""
import argparse
import json
from pathlib import Path
from xml.etree import ElementTree

from runtime.phase16 import digest, read
from tools.v12.offline import write
from tools.v12.phase23 import verify
from tools.v12.plan import make_plan


def contract_gate(summary):
    c=summary["challenge"]
    legacy=summary["legacy"]
    micro=summary["micro"]
    positives=[r for r in micro if r["variant"]=="positive"]
    eq=[r for r in micro if r["variant"]=="paraphrase"]
    opposite=[r for r in micro if r["variant"]=="permission"]
    correct=sum(r["promoted"] for r in positives if r["expected_promotion"])
    false=sum(r["promoted"] for r in positives if not r["expected_promotion"])
    by={(r["family"],r["case"]):r for r in eq}
    agreement=sum(r["promoted"]==r["expected_promotion"] and by[r["family"],r["case"]]["promoted"]==r["expected_promotion"] and r["support_sha256"]==by[r["family"],r["case"]]["support_sha256"] for r in positives)
    checks={"legacy_positive":sum(r["activation"] for r in legacy if r["variant"]=="positive")==5,
            "legacy_paraphrase":sum(r["activation"] for r in legacy if r["variant"]=="paraphrase")==5,
            "legacy_contrary":not any(r["activation"] for r in legacy if r["variant"]=="contrary"),
            "challenge_positive":c["positive"]["matched"]>=36 and min(c["positive"]["per_family"].values())>=6,
            "challenge_negative":c["opposite"]["strong"]+c["permission"]["strong"]==0,
            "challenge_exception":c["exception"]["matched"]>=18,"challenge_conflict":c["unknown"]["strong"]==0,
            "micro_true_promotion":correct>=18,"micro_no_false_promotion":false==0,
            "micro_equivalence":agreement>=.95*len(positives),"micro_inverse":not any(r["promoted"] for r in opposite),"micro_citations":not any(r["citation_errors"] for r in micro)}
    return checks,{"positive_promoted":correct,"false_promoted":false,"equivalence":agreement,"micro_count":len(positives),"correct_paraphrase_promotion":sum(r["expected_promotion"] and r["promoted"] for r in eq),"positive_rejected":sum(r["expected_promotion"] and not r["promoted"] for r in positives)}


def test_counts(path):
    root=ElementTree.parse(path).getroot()
    suites=[root] if root.tag=="testsuite" else root.findall("testsuite")
    return {k:sum(int(s.get(k,"0")) for s in suites) for k in ("tests","failures","errors","skipped")}


def verdict(args):
    ev=read(args.evaluation/"summary.json"); ef=read(args.evaluation/"freeze.json")
    for name,sha in ef["sha256"].items():
        if Path(name).name!=name or digest(args.evaluation/name)!=sha:raise ValueError("evaluation changed")
    verification=verify(args.verification,"verify"); isolated=verify(args.isolated,"verify")
    if verification["generation_sha256"]!=ev["generation_sha256"] or isolated["generation_sha256"]!=ev["generation_sha256"]:raise ValueError("verification does not bind evaluation")
    checks22,stats22=contract_gate(read(args.contracts)); replay=read(args.replay); tests=test_counts(args.tests)
    previous=read(args.previous_static); historical=read(args.historical); plan=read(args.old_plan)
    if digest(args.old_plan)!="294379ee0a456574007b045d0c72341a506b209e53c25b290ea3b0c843277078":raise ValueError("historical plan mismatch")
    hist=historical["coverage_including_history"]
    if hist!={"attempts":4,"pairs_passed":0,"distinct_development_defects":1,"distinct_blind_defects":0}:raise ValueError("historical qualification changed")
    reserves=dict(plan["stages"][0]["reserves"])
    for stage in historical["history"]:
        for pair in stage["pairs"]:
            reserves[pair["task"]]=max(reserves[pair["task"]],*(r["total_tokens"] for r in pair["arms"]))
    tests_pass=tests["tests"]>=496 and not any(tests[x] for x in ("failures","errors","skipped"))
    iso=all(all(x.values()) for x in isolated["matches"].values())
    old_tests=test_counts(args.baseline_tests)
    old_replies=[json.loads(line) for line in args.baseline_replay.read_text().splitlines()]
    old_summary=read(args.baseline_evaluation)
    g19=old_tests=={"tests":451,"failures":0,"errors":0,"skipped":0} and len(old_replies)==6 and sum(r["replies"] for r in old_replies)==18 and all(old_summary["gate"].values()) and all(old_summary["extra"].values())
    gate={"G19":"PASS" if g19 else "INVALID_BASELINE","G20":"PASS" if ev["gates"]["G20_recall"] and ev["gates"]["G20_no_regression"] else "FAIL",
          "G21":"PASS" if all(previous["gate21"].values()) else "FAIL","G22":"PASS" if all(checks22.values()) else "FAIL",
          "G23":"PASS" if all(ev["gates"].values()) and all(checks22.values()) and all(previous["gate21"].values()) else "FAIL",
          "G24":"PASS" if replay["engineering_pass"] else "FAIL"}
    engineering=g19 and tests_pass and iso and ev["gates"]["cli_replay"] and ev["groups"]["main"]["citation_errors"]==0 and replay["engineering_pass"]
    payload=make_plan(reserves,offline_pass=all(x=="PASS" for x in gate.values()),common_client=replay["selected_common_client"],generation_sha256=ev["generation_sha256"],verification_sha256=digest(args.verification/"freeze.json"))
    gate.update(G25="PLAN_ONLY_VALID" if tests_pass else "FAIL",G26="PROTOCOL_ONLY")
    result={"schema":"phase23-v12","gates":gate,"G22":checks22,"G22_stats":stats22,"G23":ev["gates"],"tests":tests,
            "engineering":"PASS" if engineering else "PARTIAL","offline_research":"PASS" if all(gate[x]=="PASS" for x in ("G19","G20","G21","G22","G23")) else "FAIL",
            "cost_engineering":gate["G24"],"agent_validation":"NOT_RUN","generalization":"NOT_RUN","overall_research":"INCOMPLETE",
            "session_count":0,"heldout_opened":0,"historical":hist,"plan_status":payload["status"],"independent_sandbox_replay":iso,
            "evidence_sha256":{"evaluation":digest(args.evaluation/"freeze.json"),"verification":digest(args.verification/"freeze.json"),"isolated":digest(args.isolated/"freeze.json"),"contracts":digest(args.contracts),"replay":digest(args.replay),"tests":digest(args.tests),"historical":digest(args.historical),"baseline_tests":digest(args.baseline_tests),"baseline_replay":digest(args.baseline_replay),"baseline_evaluation":digest(args.baseline_evaluation),"previous_static":digest(args.previous_static)}}
    evidence=result["evidence_sha256"]
    values={"G19":(old_tests["tests"],451,"baseline_tests"),"G20":(ev["groups"]["main"]["recall"],.85,"evaluation"),"G21":(previous["gate21"],"all true","previous_static"),"G22":(checks22,"all true","contracts"),"G23":(ev["gates"],"all true","evaluation"),"G24":(replay["combined"],"per-arm non-regression","replay"),"G25":(payload["sessions_authorized"],0,"tests"),"G26":(payload["heldout_opened"],0,"tests")}
    result["gate_records"]=[{"schema":"phase23-v12","gate":name,"status":status,"value":values[name][0],"threshold":values[name][1],"denominator":451 if name=="G19" else 6 if name in ("G20","G23") else None,"baseline_sha256":evidence["baseline_evaluation"],"evidence_sha256":evidence[values[name][2]],"reason":"Measured frozen evidence; retained negative results" if status=="FAIL" else "Verified or protocol-only as indicated"} for name,status in gate.items()]
    args.output.mkdir(mode=0o700)
    write(args.output/"gates.json",result);write(args.output/"plan-only.json",payload)
    print(json.dumps(result,indent=2))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("evaluation","verification","isolated","contracts","replay","tests","previous-static","historical","old-plan","baseline-tests","baseline-replay","baseline-evaluation","output"):
        p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--plan-only",action="store_true",required=True)
    verdict(p.parse_args())


if __name__=="__main__":main()
