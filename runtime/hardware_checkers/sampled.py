"""Evaluate explicit cycle-sampled public RTL contracts."""
from runtime.hardware_checkers import Finding, Status
from runtime.waveform.clock_mapper import ClockMapper


def from_wave(wave, clock, signals):
    """Project values immediately before each confirmed rising edge."""
    mapper = ClockMapper(wave, {"clock": {"signal": clock}})
    if mapper.uncertain["clock"]:
        raise ValueError("ambiguous clock transitions in capture")
    rows = []
    for edge in mapper.edges["clock"]:
        row = {"cycle": mapper.cycle("clock", edge)}
        for field, name in signals.items():
            value = wave.value(name, edge, before=True)
            row[field] = int(value, 2) if value and set(value) <= {"0", "1"} else None
        rows.append(row)
    return rows


def ready_valid(rows, *, payload, flush="reset"):
    assumptions = ("A transfer occurs on valid and ready.",
                   "The source holds valid and payload across a stall, except during the declared flush.")
    fields = ("valid", "ready", *payload)
    checks = []
    for previous, current in zip(rows, rows[1:]):
        if previous.get(flush) != 0 or current.get(flush) != 0:
            continue
        if (previous.get("valid"), previous.get("ready")) != (1, 0):
            continue
        if not _known(previous, fields) or not _known(current, fields):
            continue
        bad = current["valid"] == 0 or any(previous[key] != current[key] for key in payload)
        checks.append((bad, {"previous": previous, "current": current}))
    return _result("READY_VALID.STABILITY", rows, checks, assumptions)


def fifo(rows, *, depth, pointers=False):
    if type(depth) is not int or depth < 1:
        raise ValueError("FIFO depth must be positive")
    assumptions = ("Single clock with pre-edge samples and accepted push/pop events.",
                   "Simultaneous push/pop may exchange a word at full or bypass at empty.",
                   "Enabled pointers advance once per corresponding accepted event.")
    checks = []
    for index, row in enumerate(rows):
        fields = ("push", "pop", "occupancy", "full", "empty")
        if row.get("reset") != 0 or not _known(row, fields):
            continue
        occupancy = row["occupancy"]
        after = occupancy + row["push"] - row["pop"]
        bad = (not 0 <= occupancy <= depth or not 0 <= after <= depth
               or row["full"] != (occupancy == depth) or row["empty"] != (occupancy == 0))
        evidence = {"current": row, "expected_next_occupancy": after, "depth": depth}
        following = rows[index + 1] if index + 1 < len(rows) else {}
        if following.get("reset") == 0 and _known(following, ("occupancy",)):
            evidence["next"] = following
            bad |= following["occupancy"] != after
            if pointers and _known(row, ("wr_ptr", "rd_ptr")) and _known(following, ("wr_ptr", "rd_ptr")):
                expected = {"wr_ptr": (row["wr_ptr"] + row["push"]) % depth,
                            "rd_ptr": (row["rd_ptr"] + row["pop"]) % depth}
                evidence["expected_pointers"] = expected
                bad |= any(following[key] != value for key, value in expected.items())
        checks.append((bad, evidence))
    return _result("FIFO.ACCOUNTING", rows, checks, assumptions)


def reset(rows, *, cleared, flush="reset"):
    assumptions = ("Fields must have the specified initialized values one edge after reset was sampled.",)
    checks = []
    for previous, current in zip(rows, rows[1:]):
        if previous.get(flush) != 1 or not _known(current, cleared):
            continue
        actual = {field: current[field] for field in cleared}
        checks.append((actual != cleared, {"cycle": current["cycle"], "expected": cleared, "actual": actual}))
    return _result("RESET.INITIALIZATION", rows, checks, assumptions)


def fsm(rows, *, transitions, trigger_fields=()):
    assumptions = ("The public transition table gives exhaustive legal successors per state and trigger.",
                   "State at sample N+1 reflects the inputs sampled at N.")
    checks = []
    for index, row in enumerate(rows):
        if row.get("reset") != 0 or not _known(row, ("state",)):
            continue
        state = row["state"]
        illegal = state not in transitions
        checks.append((illegal, {"current": row, "legal_states": sorted(transitions)}))
        following = rows[index + 1] if index + 1 < len(rows) else {}
        if (illegal or following.get("reset") != 0
                or not _known(row, trigger_fields) or not _known(following, ("state",))):
            continue
        trigger = tuple(row[field] for field in trigger_fields)
        legal = transitions[state].get(trigger)
        if legal is not None:
            checks.append((following["state"] not in legal,
                           {"current": row, "next": following, "legal_successors": sorted(legal)}))
    return _result("FSM.TRANSITION", rows, checks, assumptions)


def _known(row, fields):
    return all(row.get(field) is not None for field in fields)


def _result(rule, rows, checks, assumptions):
    failed = [evidence for violation, evidence in checks if violation]
    status = Status.SIMULATION_VIOLATION if failed else Status.INCONCLUSIVE
    explanation = ("A sampled observation violated the public contract." if failed
                   else "No violation was established in the available samples.")
    return Finding(rule, status, "error" if failed else "info", None,
                   {"sample_count": len(rows), "checks": len(checks), "violation_count": len(failed),
                    "first_violation": failed[0] if failed else None}, explanation, assumptions)


def ordered_transfers(rows, *, expected, fields, drained):
    """Compare accepted output beats against a public transaction oracle."""
    assumptions = ("The oracle is ordered and scoped to this observation window.",
                   "A missing beat is actionable only after the public drain interval completes.")
    checks = []
    index = 0
    unknown = False
    for row in rows:
        reset_state = row.get("reset")
        if reset_state == 1:
            continue
        if reset_state is None or not _known(row, ("valid", "ready")):
            unknown = True
        if unknown or (row["valid"], row["ready"]) != (1, 1):
            continue
        if not _known(row, fields):
            unknown = True
            continue
        actual = tuple(row[key] for key in fields)
        wanted = expected[index] if index < len(expected) else None
        checks.append((wanted != actual, {"cycle": row["cycle"], "transfer": index,
                                          "expected": wanted, "actual": actual, "fields": fields}))
        index += 1
    if drained and not unknown:
        checks.append((index != len(expected), {"expected_transfers": len(expected), "actual_transfers": index}))
    return _result("READY_VALID.ORDERED_TRANSFERS", rows, checks, assumptions)
