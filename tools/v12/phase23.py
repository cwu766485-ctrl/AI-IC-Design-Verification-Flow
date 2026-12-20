"""P1/R13/E5 public-only generation and independent replay.

Existing Phase20/21 seals remain byte-for-byte unchanged. R13 is a newly
registered composition; the frozen P1 and earlier static result are inputs.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import resource
import time

from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.localization.obligation_trace import promote
from runtime.localization.ranking_forensics import key
from runtime.phase16 import digest, read
from runtime.phase16f import canonical_sha, code_hashes
from runtime.phase16q import query_run
from runtime.v12.static_localization import localize
from tools.v12.contracts import enabled
from tools.v12.offline import PROTOCOL, input_context, verify_freeze, write
from tools.v12.witness import observe_contracts

SCHEMA = "phase23-v12"
GROUPS = ("B0", "B1", "B2", "B3", "B4", "main", "E1", "original_projection", "backward", "without_port", "without_control", "without_latched", "without_address", "fanout")
ROOT = Path(__file__).resolve().parents[2]


def implementation():
    paths = sorted((ROOT / "tools/v12").glob("*.py"))
    return {**code_hashes(), **{p.relative_to(ROOT).as_posix(): digest(p) for p in paths if p.name in {"contracts.py", "witness.py", "phase23.py"}}}


def reindex(rows):
    return [{**r,"rank":i} for i,r in enumerate(rows,1)]


def apply_static(debug, rows, contracts, mode):
    if mode != "off" and any(enabled(c) and c["family"] in {"drain", "residency"} for c in contracts):
        return localize(debug, rows, mode=mode)
    return rows, {"status":"NO_EXPLICIT_WAIT_OBLIGATION", "groups":[]}


def packet(debug, rows, shared, evidence="E5", ranking_mode="R13"):
    debug.ranking_mode = ranking_mode
    debug.config = {**debug.config, "ranking_mode": ranking_mode, "evidence_mode": evidence}
    debug.ranking = rows
    debug.candidates = shared + rtl_candidates(debug.store, rows[:200])
    debug.init_delivery_state()
    return query_run(debug)


def one(task, baseline, previous, supplemental, output, cache, main_only=False):
    started = time.monotonic()
    name, root, cfg, old = input_context(task, baseline)
    prior = read(previous / (name + ".json"))
    p0, p1 = prior["base"], prior["pool"]
    debug = HardwareDebug(root, {**cfg,"ranking_mode":"R11"}, cache_dir=cache)
    r11 = debug.ranking
    if r11 != old["rankings"]["R11"] or set(map(key,r11)) != set(map(key,p0)) or p1[:len(p0)] != p0:
        raise ValueError("frozen P0 or R11 sequence changed")
    if len(set(map(key,p1))) != len(p1):
        raise ValueError("duplicate P1")
    order = reindex(r11 + p1[len(p0):])
    shared = [i for i in debug.candidates if i["kind"] != "RTL"]
    contracts, events, witness = observe_contracts(debug, order)
    supported, chosen = promote(order, events)
    main, static = apply_static(debug, supported, contracts, "bidirectional")
    ranking = {"main":main}
    deliveries = {"main":packet(debug, main, shared)}
    if not main_only:
        # Original B0 and B1 replies are already sealed. Retain their exact
        # historic artifacts rather than rerunning formally consumed results.
        ranking.update(B0=p0,B1=p1)
        deliveries.update(B0=old["packets"]["R12/E5"],B1=prior["deliveries"]["off"])
        original_keys = set(map(key,p0))
        p0events = [e for e in events if key(e) in original_keys]
        b2,_ = promote(r11,p0events)
        b3,_ = apply_static(debug,b2,contracts,"bidirectional")
        backward,_ = apply_static(debug,supported,contracts,"backward")
        _, orig_events, _ = observe_contracts(debug, order, original_projection=True)
        orig,_ = promote(order,orig_events)
        orig,_ = apply_static(debug,orig,contracts,"bidirectional")
        ranking.update(B2=b2,B3=b3,B4=supported,E1=main,original_projection=orig,backward=backward)
        for family, keys in prior["ablations"].items():
            selected = set(map(tuple,keys))
            reduced = reindex([row for row in order if key(row) in selected])
            ranks,_ = promote(reduced,[e for e in events if key(e) in selected])
            ranking["without_"+family],_ = apply_static(debug,ranks,contracts,"bidirectional")
        fanout = read(supplemental / (name+".json"))["fanout_control"]
        fanout_rows = reindex(r11 + [{"path":p,"start_line":lo,"end_line":hi,"rank":0,"score":0.0,"signals":[],"reasons":["fanout control"],"kinds":[]} for p,lo,hi in fanout])
        ranking["fanout"],_ = apply_static(debug,promote(fanout_rows,[e for e in events if key(e) in set(map(key,fanout_rows))])[0],contracts,"bidirectional")
        for group in GROUPS:
            if group not in deliveries:
                deliveries[group] = packet(debug,ranking[group],shared,"E1" if group=="E1" else "E5")
    for group, rows in ranking.items():
        if len(rows) != len(set(map(key,rows))) or [r["rank"] for r in rows] != list(range(1,len(rows)+1)):
            raise ValueError("rank sequence or candidate identity changed")
        if group in {"B0","B2","B3"} and set(map(key,rows)) != set(map(key,p0)) or group in {"B1","B4","main","E1","original_projection","backward"} and set(map(key,rows)) != set(map(key,p1)):
            raise ValueError("reorder changed pool")
    raw = {"task":name, "ranking":ranking,"delivery":deliveries,"contracts":contracts,"events":events,"selected":chosen,"witness":witness,"static":static,
           "total_lines":prior["total_lines"],"waveform":prior["waveform"],"log_compression":old["compression"]["compression_ratio"],
           "seconds":time.monotonic()-started,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    write(output/(name+".json"),raw)
    print("generated",name,flush=True)
    return name


def input_seals(args):
    if digest(args.catalog) != PROTOCOL["catalog_sha256"] or digest(args.baseline/"generation-freeze.json") != PROTOCOL["baseline_freeze_sha256"]:
        raise ValueError("unregistered inputs")
    old=read(args.baseline/"generation-freeze.json")
    for path, sha in old["sha256"].items():
        if Path(path).name != path or digest(args.baseline/path)!=sha: raise ValueError("old rank seal mismatch")
    prior=verify_freeze(args.previous,"generate")
    side=read(args.supplemental/"freeze.json")
    if side["generation_sha256"] != digest(args.previous/"freeze.json") or side["tasks"] != prior["tasks"]: raise ValueError("supplemental scope changed")
    for path, sha in side["sha256"].items():
        if Path(path).name != path or digest(args.supplemental/path)!=sha: raise ValueError("side seal mismatch")
    tasks=[t for t in read(args.catalog) if t["split"]=="development"]
    if sorted(t["challenge_id"] for t in tasks)!=prior["tasks"]: raise ValueError("development scope changed")
    return tasks


def run(args):
    tasks=input_seals(args)
    args.output.mkdir(mode=0o700)
    code=implementation()
    with ProcessPoolExecutor(max_workers=args.jobs,max_tasks_per_child=1) as executor:
        names=sorted(f.result() for f in [executor.submit(one,t,args.baseline,args.previous,args.supplemental,args.output,args.cache,args.action=="verify") for t in (tasks if args.action=="generate" else reversed(tasks))])
    if code != implementation(): raise ValueError("code changed during execution")
    seal={"schema":SCHEMA,"stage":args.action,"tasks":names,"implementation":code,"protocol_sha256":digest(ROOT/"configs/v1.2/closure-protocol.json"),
          "previous_sha256":digest(args.previous/"freeze.json"),"sha256":{name+".json":digest(args.output/(name+".json")) for name in names}}
    if args.action=="verify":
        old=verify(args.frozen,"generate")
        matches={}
        for name in names:
            a,b=read(args.frozen/(name+".json")), read(args.output/(name+".json"))
            matches[name]={"rank":a["ranking"]["main"]==b["ranking"]["main"],"queries":a["delivery"]["main"]["queries"]==b["delivery"]["main"]["queries"]}
        seal.update(generation_sha256=digest(args.frozen/"freeze.json"),matches=matches)
        if not all(all(r.values()) for r in matches.values()): raise ValueError("main independent replay diverged")
    write(args.output/"freeze.json",seal)


def verify(directory, stage):
    seal=read(directory/"freeze.json")
    if seal["schema"]!=SCHEMA or seal["stage"]!=stage or seal["implementation"]!=implementation() or seal["protocol_sha256"]!=digest(ROOT/"configs/v1.2/closure-protocol.json"):
        raise ValueError("R13 code, protocol or schema mismatch")
    if len(set(seal["tasks"]))!=6 or set(seal["sha256"])!={n+".json" for n in seal["tasks"]}: raise ValueError("incomplete six tasks")
    for name,sha in seal["sha256"].items():
        if Path(name).name!=name or digest(directory/name)!=sha: raise ValueError("R13 output changed")
    return seal


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["generate","verify"])
    for arg in ("catalog","baseline","previous","supplemental","output","cache"):
        p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--frozen",type=Path)
    p.add_argument("--jobs",type=int,default=2)
    run(p.parse_args())


if __name__ == "__main__": main()
