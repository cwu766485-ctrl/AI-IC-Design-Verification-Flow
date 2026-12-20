"""Offline two-query diagnostic experiments on locally generated protocol fixtures."""
import csv
from hashlib import sha256
import importlib.util
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

from tools.v12.transfer.simulate import run_sv
from tools.v14.diagnostic_select import retain

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parents[1] / "configs/v1.4/contracts/diagnose.json"
DEV = range(1, 6)
GROUPS = {"clean": (0,), "development": DEV, "outside": range(6, 9)}
SELECTOR = HERE / "diagnostic_select.py"


def _write(path, data):
    with path.open("x") as out:
        json.dump(data, out, indent=2, sort_keys=True)
        out.write("\n")


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _prototype(kit, out):
    """Reproduce both KIT receipts before the separate blinded-to-probes search."""
    reference = json.loads((kit / "demo_result.json").read_text())
    timings = {}
    for name, options in (("python", []), ("sv", ["--sv"])):
        start = perf_counter()
        proc = subprocess.run([sys.executable, "-IB", str(kit / "demo_buffer.py"), *options],
                              capture_output=True, text=True, timeout=120, cwd=out)
        timings[name] = perf_counter() - start
        (out / f"demo-{name}.stderr").write_text(proc.stderr)
        (out / f"demo-{name}.json").write_text(proc.stdout)
        proc.check_returncode()
        expected = dict(reference, sv="27 runs matched Python") if options else reference
        if json.loads(proc.stdout) != expected:
            raise ValueError("KIT diagnostic mismatch")
    spec = importlib.util.spec_from_file_location("buffer_demo", kit / "demo_buffer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, dict(wall_s=timings, runs_matched=27, diagnostic_only=True,
                        dev_all_detected=reference["dev_kill_histogram"]["5"],
                        known_joint_signatures=reference["joint_signatures"])


def memory_trace(pattern):
    """Scoreboard with outstanding response and commit-on-edge writes."""
    contents = {0: 0, 1: 0}
    due = {}
    trace = []
    for cycle, op in enumerate([*pattern, "-", "-"]):
        if op not in {"-", "0", "1", "A", "B", "C", "R"}:
            raise ValueError("untrusted action")
        addr = int(op in ("1", "B"))
        word = (23 + cycle * 41) % 256
        trace.append((int(op == "R"), int(op in ("0", "1")), int(op in ("A", "B", "C")),
                      int(op == "C"), addr, word, int(cycle in due), due.get(cycle, 0)))
        if op == "R":
            contents = {0: 0, 1: 0}
        elif op in ("0", "1"):
            due[cycle + 1] = contents[addr]
        elif op in ("A", "B"):
            contents[addr] = word
    return trace


def memory_first(trace, bug):
    """Executable behavioral hypotheses, distinct from the address scoreboard."""
    state = [0, 0]
    valid, data, pending = False, 0, None
    for cycle, (rst, rd, wr, cancel, addr, word, expected_v, expected_data) in enumerate(trace):
        if valid != expected_v:
            return cycle, "valid"
        if valid and data != expected_data:
            return cycle, "data"
        if rst:
            valid, pending = False, None
            if bug != 7:
                state = [0, 0]
            continue
        if wr and (not cancel or bug == 8) and bug != 1:
            state[addr] = word
        if bug == 3:
            valid, data = pending is not None, pending
            pending = state[addr] if rd else None
        else:
            valid = rd or (bug == 4 and valid)
            if rd:
                data = state[0 if bug == 2 else addr] ^ {5: 1, 6: 128}.get(bug, 0)
    return None


def _render(module, protocol, trace):
    if protocol == "buffer":
        return module.render(trace).replace("if(ready !==",
            'if((^{ready,full}) === 1\'bx || (full && (^q) === 1\'bx)) '
            'begin $display("UNKNOWN"); $finish; end\nif(ready !==')
    lines = ["module tb;", "reg clk=0, rst=1, rd=0, wr=0, cancel=0, addr=0; reg [7:0] d=0;",
             "wire valid; wire [7:0] q;", "memory dut(clk,rst,rd,wr,cancel,addr,d,valid,q);",
             "initial begin #5; clk=1; #5; clk=0; rst=0;"]
    for i, (rst, rd, wr, cancel, addr, d, valid, q) in enumerate(trace):
        lines.extend([
            f"rst={rst}; rd={rd}; wr={wr}; cancel={cancel}; addr={addr}; d={d}; #4;",
            'if(valid === 1\'bx || valid === 1\'bz || (valid && (^q) === 1\'bx)) '
            'begin $display("UNKNOWN"); $finish; end',
            f'if(valid !== 1\'b{valid}) begin $display("FAIL {i} valid"); $finish; end',
            f'if(valid && q !== 8\'d{q}) begin $display("FAIL {i} data"); $finish; end',
            "#1; clk=1; #5; clk=0;"])
    return "\n".join(lines + ['$display("PASS"); $finish; end', "endmodule", ""])


def _signature(first):
    return "PASS" if first is None else f"FAIL {first[0]} {first[1]}"


def parse_run(result, length, legal):
    """No kill for X/Z, invalid actions, incomplete output, timeout, or build errors."""
    if not legal or not result.get("ok"):
        return "UNKNOWN"
    lines = [s for s in result["stdout"].splitlines() if "$finish called at" not in s]
    if lines == ["PASS"]:
        return "PASS"
    if len(lines) == 1:
        match = re.fullmatch(r"FAIL (\d+) (ready|valid|data)", lines[0])
        if match and int(match[1]) < length:
            return lines[0]
    return "UNKNOWN"


def _samples(sig, length):
    return int(sig.split()[1]) + 1 if sig.startswith("FAIL ") else length


def _search(module, protocol, cfg, root):
    spec = cfg["protocols"][protocol]
    start = perf_counter()
    traces, costs, actions = [], 0, []
    index = {}
    for pattern in product(spec["actions"], repeat=spec["slots"]):
        index["".join(pattern)] = len(traces)
        if protocol == "buffer":
            trace = module.test([(int(a), int(b)) for a, b in pattern])
            transactions = sum(a == "1" for a, _ in pattern)
            predict = module.first
        else:
            trace = memory_trace(pattern)
            transactions = sum(a not in ("-", "R") for a in pattern)
            predict = memory_first
        values = [_signature(predict(trace, b)) for b in DEV]
        costs += sum(_samples(value, len(trace)) for value in values)
        actions.append(dict(predictions=values, cost=[len(trace), transactions]))
        traces.append(trace)
    packet = dict(contract=spec["status"] == "SPEC", seed=cfg["seed"], policies=cfg["policies"],
                  common=[index[p] for p in spec["common"]], actions=actions)
    _write(root / "signatures.json", packet)
    generated = perf_counter() - start
    # Only mount this pure planner and the system Python. No DUTs, KIT, results or labels.
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr",
               "--ro-bind", "/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
               "--tmpfs", "/tmp", "--ro-bind", str(SELECTOR), "/plan.py",
               "--chdir", "/tmp", "--", "/usr/bin/python3.12", "-ISB", "/plan.py"]
    plans = []
    start = perf_counter()
    for reverse in (False, True):
        if reverse:
            packet["policies"] = packet["policies"][::-1]
        result = subprocess.run(command, input=json.dumps(packet), capture_output=True, text=True,
                                check=True, timeout=30, env={"PATH": "/usr/bin", "LANG": "C.UTF-8"})
        plans.append(json.loads(result.stdout))
    if plans[0] != plans[1] or plans[0]["status"] != "PLANNED":
        raise RuntimeError("planner isolation/replay failure")
    _write(root / "policy.json", plans[0])
    cost = dict(actions=len(actions), dev_predictions=len(actions) * len(DEV),
                dev_cycles=costs, dev_wall_s=generated, planner_wall_s_both_orders=perf_counter()-start,
                planner="bwrap --unshare-all", reverse_policy_order_equal=True,
                table_sha256=_digest(root / "signatures.json"), plan_sha256=_digest(root / "policy.json"),
                candidate_evaluations_per_order={k: p["candidate_evaluations"]
                                                 for k, p in plans[0]["policies"].items()})
    return traces, actions, plans[0]["policies"], cost


def _cite(bench, sig, prefix):
    """Pin the sampled stimulus and checker guard, without inferring root cause."""
    lines = bench.splitlines()
    checker = next(i for i, s in enumerate(lines, 1) if f'"{sig}"' in s)
    stimulus = max(i for i, s in enumerate(lines, 1) if "#4;" in s)
    if checker <= stimulus or not prefix:
        raise ValueError("citation out of bounds")
    return [dict(role=role, file="bench.sv", line=i, text=lines[i-1],
                 sha256=sha256(lines[i-1].encode()).hexdigest())
            for role, i in (("stimulus", stimulus), ("guard", checker))]


def _case(module, protocol, rtl, group, bug, policy, plan, actions, traces, root):
    start = perf_counter()
    design = f"`define MUT {bug}\n" + rtl
    actual = []
    active = list(range(len(DEV)))
    first_correct = first_correct_s = None
    queries = replays = samples = replay_samples = errors = conflicts = 0
    trace_id = plan["first"]
    known = group == "development"
    for turn in range(1, 3):
        trace = traces[trace_id]
        bench = _render(module, protocol, trace)
        directory = root / f"q{turn}"
        rec = run_sv(design, bench, directory)
        queries += int((directory / "design.vvp").exists())
        obs = parse_run(rec, len(trace), legal=True)
        consumed = _samples(obs, len(trace)) if obs != "UNKNOWN" else None
        if consumed is not None:
            samples += 1 + consumed
        entry = dict(index=trace_id, observation=obs, error=rec["error"])
        if obs.startswith("FAIL "):
            # A deterministic first mismatch requires all earlier samples to pass.
            # Prefix means fixed reset and truncation, not deletion of arbitrary inputs.
            prefix = trace[:consumed]
            replay = _render(module, protocol, prefix)
            rep = run_sv(design, replay, directory / "replay")
            replays += int((directory / "replay/design.vvp").exists())
            check = parse_run(rep, len(prefix), legal=True)
            if check != "UNKNOWN":
                replay_samples += 1 + _samples(check, len(prefix))
            if check != obs:
                conflicts += 1
                entry.update(status="CONFLICT", unresolved=["prefix mismatch"], replay=check)
                obs = "UNKNOWN"
            else:
                citations = _cite(replay, obs, prefix)
                entry.update(prefix=prefix, citations=citations, replay=check, status="OBSERVED")
                _write(directory / "replay/evidence.json", entry)
        errors += int(obs == "UNKNOWN")
        # Apply a precommitted transition. Never give the policy an unseen signature.
        preds = actions[trace_id]["predictions"]
        active = [i for i in retain(preds, obs) if i in active]
        if not active:
            entry.update(status="OUTSIDE_DICTIONARY", unresolved=["no compatible development hypothesis"])
        entry.update(accepted=obs, compatible=active)
        actual.append(entry)
        if known and active == [bug-1] and first_correct is None and obs.startswith("FAIL "):
            first_correct, first_correct_s = turn, perf_counter() - start
        trace_id = plan["next"].get(obs, plan["next"]["UNKNOWN"])
    _write(root / "observations.json", actual)
    wrong_exclusion = known and bug - 1 not in active
    return dict(protocol=protocol, policy=policy, group=group, case=bug,
                first=actual[0]["accepted"], second=actual[1]["accepted"],
                detected=int(any(r["accepted"].startswith("FAIL ") for r in actual)),
                first_correct_query=first_correct, first_correct_s=first_correct_s,
                compatible=len(active), outside_exit=int(not active), unknown=errors,
                conflicts=conflicts, false_exclusion=int(wrong_exclusion) if known else None,
                query_runs=queries, query_cycles=samples, replay_runs=replays, replay_cycles=replay_samples,
                total_runs=queries+replays, total_cycles=samples+replay_samples,
                wall_s=perf_counter()-start, verified=False)


def _summary(rows):
    totals = {key: sum(r[key] for r in rows) for key in
              ("detected", "outside_exit", "unknown", "conflicts", "query_runs", "query_cycles",
               "replay_runs", "replay_cycles", "total_runs", "total_cycles", "wall_s")}
    known = [r for r in rows if r["group"] == "development"]
    correct = [r for r in known if r["first_correct_query"] is not None]
    return dict(**totals, cases=len(rows), compatible_sizes=sorted(r["compatible"] for r in rows),
                correct_after_one=sum(r["first_correct_query"] == 1 for r in correct),
                correct_after_two=len(correct), correct_denominator=len(known),
                false_exclusions=sum(r["false_exclusion"] for r in known),
                false_exclusion_rate=sum(r["false_exclusion"] for r in known)/len(known) if known else None)


def run(out: Path, kit: Path):
    """No shared output, no external DUT execution and no training on diagnostic probes."""
    out, kit = Path(out).resolve(), Path(kit).resolve()
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    cfg = json.loads(CONFIG.read_text())
    _write(out / "protocol.json", cfg)
    module, prototype = _prototype(kit, out)
    start = perf_counter()
    rows, search, scores = [], {}, {}
    for protocol in cfg["protocols"]:
        root = out / protocol
        root.mkdir()
        traces, actions, plans, search[protocol] = _search(module, protocol, cfg, root)
        rtl = ((kit / "buffer.sv") if protocol == "buffer" else HERE / "diagnostic_memory.sv").read_text()
        scores[protocol] = {}
        for policy in cfg["policies"]:
            scores[protocol][policy] = {}
            for group, variants in GROUPS.items():
                experiment = [_case(module, protocol, rtl, group, b, policy, plans[policy],
                                    actions, traces, root / policy / str(b)) for b in variants]
                rows.extend(experiment)
                scores[protocol][policy][group] = _summary(experiment)
    # Separate X control. Neither target nor score, with no functional kill.
    control = run_sv("`define MUT 9\n" + (HERE / "diagnostic_memory.sv").read_text(),
                     _render(module, "memory", memory_trace("A0B1")), out / "x-control")
    x_status = parse_run(control, 6, True)
    if not control["ok"] or x_status != "UNKNOWN" or not control["stdout"].startswith("UNKNOWN"):
        raise ValueError("mandatory X control failed")
    _write(out / "private-results.json", rows)
    public = out / "public"
    public.mkdir()
    # Pseudonyms are local to protocol/group. No truth, source, or stimulus in public files.
    with (public / "diagnostic.csv").open("x", newline="") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            case = list(GROUPS[row["group"]]).index(row["case"]) + 1
            writer.writerow(dict(row, case=f'{row["group"][0]}{case:02d}'))
    result = dict(schema=cfg["schema"], seed=cfg["seed"], contract_sha256=_digest(CONFIG),
                  selector_sha256=_digest(SELECTOR), prototype=prototype, protocols=scores, search=search,
                  experiment=_summary(rows), experiment_wall_s=perf_counter()-start, x_control=x_status,
                  x_control_runs=1, x_control_cycles=3, simulator=control["version"],
                  real_DUT_runs=0, real_Agent_runs=0, verified=0, diagnostic_only=True,
                  cycles="reset plus sampled cycles; unknown duration omitted from cycle totals",
                  correct="first singleton matching known hypothesis on a failing observation; outside excluded",
                  scope="two synthetic microfixtures; four repeated policies, not independent projects")
    _write(out / "simulation.json", result)
    return result
