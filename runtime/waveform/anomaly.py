"""Explicit sampled invariants for anomaly-aware ranking.

Contracts must be supplied by the public design/test specification. Normal
activity, unbounded stalls, unknown values and unrelated clocks cannot imply
an anomaly.
"""

from collections import defaultdict


def known(value):
    return isinstance(value, str) and bool(value) and set(value) <= {"0", "1"}


def check_contract(wave, clocks, contract, *, diagnostics=None, until_fs=None):
    kind = contract["kind"]
    domain = contract["domain"]
    if domain not in clocks.edges or clocks.uncertain.get(domain):
        return []
    edges = [edge for edge in clocks.edges[domain] if until_fs is None or edge <= until_fs]
    events = []
    def checked():
        if diagnostics is not None:
            diagnostics["valid_checks"] = diagnostics.get("valid_checks", 0) + 1

    def sample(signal, time):
        try:
            return wave.value(signal, time, before=True)
        except KeyError:
            return None

    def event(name, time, signals, **details):
        events.append(
            {
                "type": name,
                "time_fs": time,
                "domain": domain,
                "signals": list(dict.fromkeys(signals)),
                **details,
            }
        )

    def reset(time):
        if not contract.get("reset"):
            return False
        val = sample(contract["reset"], time)
        return val == contract.get("reset_active", "0") if val in {"0", "1"} else None

    if kind in {"update", "fsm"}:
        signal = contract["signal"]
        for old_time, time in zip(edges, edges[1:]):
            old, new = sample(signal, old_time), sample(signal, time)
            rst = reset(old_time)
            if rst is None or not known(new):
                continue
            if rst:
                expected = contract.get("reset_value")
                if known(expected) and len(expected) == len(new):
                    checked()
                if known(expected) and len(expected) == len(new) and new != expected:
                    event(
                        "RESET_VIOLATION",
                        time,
                        [signal, contract["reset"]],
                        expected=expected,
                        actual=new,
                    )
                continue
            if not known(old):
                continue
            if kind == "fsm":
                checked()
                if (old, new) not in {tuple(pair) for pair in contract["allowed"]}:
                    event("FSM_TRANSITION_VIOLATION", time, [signal], previous=old, actual=new)
                continue
            enable = sample(contract["enable"], old_time) if contract.get("enable") else "1"
            if enable not in {"0", "1"}:
                continue
            if enable == "0":
                expected = old
            elif contract.get("source"):
                expected = sample(contract["source"], old_time)
            else:
                expected = format((int(old, 2) + contract["delta"]) % (1 << len(old)), f"0{len(old)}b")
            if known(expected) and len(expected) == len(new):
                checked()
            if known(expected) and len(expected) == len(new) and new != expected:
                event(
                    "MISSING_UPDATE_VIOLATION" if new == old else "UNEXPECTED_UPDATE_VIOLATION",
                    time,
                    [
                        signal,
                        *[contract[field] for field in ("enable", "source") if contract.get(field)],
                    ],
                    expected=expected,
                    actual=new,
                )
    elif kind in {"progress", "stall"}:
        request = contract["request"]
        done = contract["done"]
        maximum = contract["max_cycles"]
        if type(maximum) is not int or maximum < 1:
            raise ValueError("explicit positive cycle bound required")
        start = None
        for cycle, time in enumerate(edges):
            a, b = sample(request, time), sample(done, time)
            if reset(time) is not False or a not in {"0", "1"} or b not in {"0", "1"}:
                start = None
                continue
            if b == "1" or (kind == "stall" and a == "0"):
                if start is not None and b == "1":
                    checked()
                start = None
            elif a == "1" and start is None:
                start = cycle
            if start is not None and cycle - start == maximum:
                checked()
                event(
                    "PROGRESS_VIOLATION" if kind == "progress" else "STALL_BOUND_VIOLATION",
                    time,
                    [request, done],
                    bound=maximum,
                )
    elif kind == "memory_raw":
        if (
            contract.get("write_domain", domain) != domain
            or contract.get("read_domain", domain) != domain
        ):
            return []  # No unsafe ordering inference across clocks.
        memory = {}
        pending = defaultdict(list)
        latency = contract["latency"]
        if type(latency) is not int or latency < 1:
            raise ValueError("positive declared read latency required")
        for i, time in enumerate(edges):
            if reset(time) is not False:
                memory.clear()
                pending.clear()
                continue
            for address, expected in pending.pop(i, []):
                actual = sample(contract["read_data"], time)
                if known(actual) and len(actual) == len(expected):
                    checked()
                if known(actual) and len(actual) == len(expected) and actual != expected:
                    event(
                        "MEMORY_RAW_VIOLATION",
                        time,
                        [
                            contract["read_address"],
                            contract["read_data"],
                            contract["write_address"],
                            contract["write_data"],
                        ],
                        address=address,
                        expected=expected,
                        actual=actual,
                    )
            w, r = sample(contract["write_enable"], time), sample(contract["read_enable"], time)
            wa, ra = sample(contract["write_address"], time), sample(contract["read_address"], time)
            if w not in {"0", "1"} or (w == "1" and not known(wa)):
                memory.clear()
                pending.clear()
                continue
            if r == "1" and known(ra) and ra in memory and not (w == "1" and ra == wa):
                pending[i + latency].append((ra, memory[ra]))
            if w == "1":
                data = sample(contract["write_data"], time)
                if known(data):
                    memory[wa] = data
                else:
                    memory.pop(wa, None)
    else:
        raise ValueError("unsupported explicit anomaly contract")
    return events


def configured_anomalies(debug):
    if not debug.wave:
        return []
    result = []
    for index, contract in enumerate(debug.config.get("anomaly_contracts", [])):
        anchor = contract["evidence"]
        if anchor["path"] not in debug.challenge["inputs"]:
            raise ValueError("anomaly contract requires sealed public evidence")
        identifier = debug.store.add_span(anchor["path"], anchor["start_line"], anchor["end_line"])
        reverse = {v: k for k, v in debug.aliases.items()}
        rows = (getattr(debug, "contract_violations", None))
        if rows is None:
            rows = check_contract(debug.wave, debug.clocks, contract)
        else:
            rows = [r for r in rows if r["contract_category"] == "anomaly" and r["contract_index"] == index]
        for row in rows:
            cutoff = getattr(debug, "observed_failure_time_fs", debug.time_fs)
            if cutoff is not None and row["time_fs"] > cutoff:
                continue
            result.append(
                {
                    **row,
                    "signals": [reverse.get(s, s) for s in row["signals"]],
                    "basis": "explicit public sampled invariant",
                    "evidence_id": identifier,
                }
            )
    return result
