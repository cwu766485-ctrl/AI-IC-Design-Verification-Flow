#!/usr/bin/env python3.12
"""Compose the matched public client with two bounded, agent-directed commands."""
import argparse
from hashlib import sha256
from io import StringIO
import json
import math
import re
import sys

# The launcher copies the registered client beside this standalone script.
if __package__:
    from tools.efficient import client as common
else:
    import common_client as common


def local_hits(pattern, roots):
    """Search in caller order, with each public text file visited at most once."""
    seen = set()
    sealed = json.loads(common.public("challenge.json").read_text())["inputs"]
    for root in roots:
        for path in sorted(root.rglob("*")) if root.is_dir() else [root]:
            if path in seen or not path.is_file() or path.resolve() != path:
                continue
            seen.add(path)
            name = path.relative_to(common.INPUT).as_posix()
            if (name not in sealed or path.suffix.lower() in {".vcd", ".fst", ".fsdb", ".vpd"}
                    or not (name.startswith("source/") or name in {"design_spec.md", "failure.log"})):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "\0" in text:
                continue
            lines = text.splitlines()
            for n, line in enumerate(lines, 1):
                if pattern.search(line):
                    yield name, n, len(lines)


_HEADER = re.compile(
    r"(E[1-9]\d{0,9}) (requested|first public failure|public spec|related log|"
    r"context (?:before|after) #\d+|hypothesis #\d+(?: \| .+?)?) "
    r"(source/.+|design_spec\.md|failure\.log):([1-9]\d{0,9})-([1-9]\d{0,9})"
)


def _blocks(reply):
    """Only complete numbered excerpts count. NEXT and raw mentions never do."""
    if (not isinstance(reply, dict) or reply.get("status") != "PASS"
            or not isinstance(reply.get("text"), str)):
        return
    lines = reply["text"].split("\n")
    for i, header in enumerate(lines):
        match = _HEADER.fullmatch(header)
        if not match:
            continue
        alias, title, path, start, end = match.groups()
        lo, hi = int(start), int(end)
        if not path.isprintable() or hi < lo or i + 1 + (hi - lo + 1) >= len(lines):
            continue
        excerpt = lines[i+1:i+2+hi-lo]
        if all(line.startswith(f"{n}: ") for n, line in enumerate(excerpt, lo)):
            yield alias, title, path, lo, hi, excerpt


def _verified_replies(ranges):
    """Reuse only this workspace's paired public gateway replies, checked against the seal."""
    paths = {row["path"] for row in ranges}
    seals = json.loads(common.public("challenge.json").read_text())["inputs"]
    source = {}
    for receipt in sorted(common.EXCHANGE.glob("evidence-reply-*")):
        if not re.fullmatch(r"evidence-reply-[a-f0-9]{32}", receipt.name):
            continue
        request = receipt.with_name(receipt.name.replace("reply", "request"))
        if any(not p.is_file() or p.resolve() != p for p in (receipt, request)):
            continue
        try:
            query = json.loads(request.read_text())
            reply = json.loads(receipt.read_text())
        except (ValueError, OSError):
            continue
        if not isinstance(query, dict) or query.get("action") not in ("brief", "cite"):
            continue
        for _, title, path, lo, hi, excerpt in _blocks(reply):
            if (query["action"] == "cite") != (title == "requested"):
                break
            if path not in paths:
                continue
            if title == "requested":
                asked = query.get("ranges")
                if not isinstance(asked, list) or not any(
                        isinstance(row, dict) and row.get("path") == path
                        and type(row.get("start_line")) is int and type(row.get("end_line")) is int
                        and row["start_line"] == lo and hi <= row["end_line"] for row in asked):
                    break
            if path not in source:
                raw = common.public(path).read_bytes()
                if sha256(raw).hexdigest() != seals.get(path):
                    raise ValueError("source seal mismatch")
                source[path] = raw.decode().splitlines()
            if hi > len(source[path]) or any(
                    line != f"{n}: {source[path][n-1]}" for n, line in enumerate(excerpt, lo)):
                break
        else:
            yield reply


def focus_plan(ranges, replies, limit):
    """Subtract complete prior citations without changing their IDs or declared spans."""
    original = ranges, "", limit
    spans = {}
    for reply in replies:
        for alias, _, path, lo, hi, _ in _blocks(reply):
            span = path, lo, hi
            if spans.setdefault(alias, span) != span:
                return original  # conflicting aliases are unsafe to reuse
    if not spans:
        return original
    fresh, used = [], {}
    for row in ranges:
        path, cur, end = row["path"], row["start_line"], row["end_line"]
        # Longest coverage first, with a stable alias tie break independent of UUID order.
        choices = sorted((lo, hi, alias)
                         for alias, (name, lo, hi) in spans.items()
                         if name == path and lo <= end and hi >= cur)
        while cur <= end:
            covering = [c for c in choices if c[0] <= cur <= c[1]]
            if covering:
                lo, hi, alias = max(covering, key=lambda c: (c[1], -int(c[2][1:])))
                used[alias] = f"{alias} {path}:{lo}-{hi}"
                cur = hi + 1
            else:
                stop = next((lo for lo, *_ in choices if lo > cur), end + 1)
                fresh.append({"path": path, "start_line": cur, "end_line": stop - 1})
                cur = stop
    if not used or len(fresh) > 12:
        return original
    hint = "SEEN " + " | ".join(used.values()) + "\n"
    remaining = limit - len(hint.encode())
    # Leave room for a numbered line and the gateway's NEXT command plus its
    # machine-readable tail. If fragmented, let paging serve the original batch.
    wire = len(json.dumps(fresh).encode())
    if remaining < 0 or (fresh and (remaining < 160 + 2 * wire or wire > 16000)):
        return original
    return fresh, hint, remaining


def focus(argv):
    parser = argparse.ArgumentParser(prog="aicflow focus", description="One citable batch of regex hits with context")
    parser.add_argument("regex")
    parser.add_argument("paths", nargs="*", help="public files/directories, default source/")
    parser.add_argument("--context", "-C", type=int, default=3)
    parser.add_argument("--hits", type=int, default=6)
    parser.add_argument("--skip", type=int, default=0, help="skip the first N matching lines")
    parser.add_argument("--limit", type=int, default=3200)
    args = parser.parse_intermixed_args(argv)
    if not (0 <= args.context <= 79 and 1 <= args.hits <= 12 and args.skip >= 0 and 1 <= args.limit <= 16000):
        parser.error("expected context 0-79, hits 1-12, skip >= 0 and limit 1-16000")
    roots = [common.public(path) for path in args.paths or ["source"]]
    ranges = []
    for index, (name, n, size) in enumerate(local_hits(re.compile(args.regex), roots)):
        if index < args.skip:
            continue
        lo, hi = max(1, n - args.context), min(size, n + args.context)
        # Adjacent matching windows can share a citation without adding a line.
        if ranges and ranges[-1]["path"] == name and lo <= ranges[-1]["end_line"] + 1:
            ranges[-1]["end_line"] = hi
        else:
            ranges.append({"path": name, "start_line": lo, "end_line": hi})
        if index + 1 == args.skip + args.hits:
            break
    if not ranges:
        raise ValueError("no matching public lines in this range")
    ranges, hint, limit = focus_plan(ranges, _verified_replies(ranges), args.limit)
    if hint:
        sys.stdout.write(hint)
    if not ranges:
        return 0
    request = {"action": "cite", "ranges": ranges, "limit": limit}
    return common.show(common.wait(common.send(request)), limit)


def delivered_aliases():
    # This is a local pre-check before spending a validation. The trusted
    # gateway independently resolves citations against its own delivery log.
    aliases = set()
    for path in common.EXCHANGE.glob("evidence-reply-*"):
        if not path.is_file() or path.resolve() != path:
            continue
        reply = json.loads(path.read_text())
        if reply.get("status") == "PASS" and isinstance(reply.get("text"), str):
            aliases.update(re.findall(r"^(E[1-9][0-9]*)\b", reply["text"], re.M))
    return aliases


def diagnosis(data):
    """Expand names and duplicate the supplied causal steps for V1 compatibility."""
    strings = {"class", "module", "signal", "cause", "fix"}
    arrays = {"steps", "signals", "invariants", "checks", "ids"}
    required = strings | arrays | {"confidence", "edits"}
    if not isinstance(data, dict):
        raise ValueError("expected a flat JSON object")
    missing = sorted(required - data.keys())
    unknown = sorted(data.keys() - required - {"time_ns", "cycle"})
    if missing:
        raise ValueError("missing fields: " + ", ".join(missing))
    if unknown:
        raise ValueError("unexpected fields: " + ", ".join(unknown))
    for key in sorted(strings):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ValueError(f"{key} must be a nonempty string")
    for key in sorted(arrays):
        if not isinstance(data[key], list) or not data[key] or not all(
                isinstance(value, str) and value.strip() for value in data[key]):
            raise ValueError(f"{key} must be a nonempty array of nonempty strings")
    confidence = data["confidence"]
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        raise ValueError("confidence must be a number between 0 and 1")
    cycle = data.get("cycle", "UNKNOWN")
    if cycle != "UNKNOWN" and (type(cycle) is not int or cycle < 0):
        raise ValueError("cycle must be a nonnegative integer or UNKNOWN")
    observed = data.get("time_ns", "UNKNOWN")
    if observed != "UNKNOWN":
        if type(observed) not in (int, float) or observed < 0 or not math.isfinite(observed):
            raise ValueError("time_ns must be a nonnegative number or UNKNOWN")
        observed = {"value": observed, "unit": "ns"}
    missing_ids = set(data["ids"]) - delivered_aliases()
    if missing_ids:
        raise ValueError("use only delivered E aliases, unknown: " + ", ".join(sorted(missing_ids)))
    challenge = json.loads(common.public("challenge.json").read_text())
    edits = data["edits"]
    if not isinstance(edits, list) or not edits:
        raise ValueError("edits must be a nonempty array of path/old/new objects")
    verified = set()
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"path", "old", "new"}:
            raise ValueError("each edit needs path, old and new")
        path = common.public(edit["path"])
        name = path.relative_to(common.INPUT).as_posix()
        if name not in verified:
            if (not name.startswith("source/") or name not in challenge["inputs"] or not path.is_file()
                    or sha256(path.read_bytes()).hexdigest() != challenge["inputs"][name]):
                raise ValueError(f"expected sealed public source: {name}")
            verified.add(name)
    return {
        "schema_version": 1, "challenge_id": challenge["challenge_id"],
        "root_cause_class": data["class"], "primary_module": data["module"],
        "primary_signal": data["signal"], "causal_facts": data["steps"],
        "patch_invariants": data["invariants"], "revalidation_stages": data["checks"],
        "diagnosis_details": {
            "first_failure_cycle": cycle, "failure_time": observed, "root_cause": data["cause"],
            "causal_propagation": data["steps"], "related_signals": data["signals"],
            "evidence_ids": data["ids"], "proposed_fix": data["fix"], "confidence": confidence,
        },
    }


def repair():
    if any((common.EXCHANGE / marker).exists() for marker in ("client-finish", "client-submission")):
        raise ValueError("validation or submission already requested")
    replay = common.EXCHANGE / "reply-1.json"
    if not replay.is_file() or replay.is_symlink() or json.loads(replay.read_text()).get("status") != "PASS":
        raise ValueError("run ./aicflow start first and confirm replay PASS")
    payload = sys.stdin.buffer.read(600001)
    if len(payload) > 600000:
        raise ValueError("repair JSON exceeds 600000 bytes")
    data = json.loads(payload)
    report = json.dumps(diagnosis(data), ensure_ascii=False, allow_nan=False).encode()
    if len(report) > 100000:
        raise ValueError("expanded diagnosis exceeds 100000 bytes")
    # The original client owns edit validation, exact replacements, the diff
    # format, one-shot markers and the public validate -> submit handshake.
    previous = sys.stdin
    try:
        sys.stdin = StringIO(json.dumps(data["edits"]))
        common.patch()
    finally:
        sys.stdin = previous
    common.save("diagnosis.json", report)
    return common.finish(False)


def main(argv):
    if argv[:1] == ["focus"]:
        return focus(argv[1:])
    if argv[:1] == ["repair"]:
        parser = argparse.ArgumentParser(prog="aicflow repair", description=(
            "Read JSON on stdin. Required edits (array of path/old/new), class, module, signal, "
            "cause, fix, confidence, and string arrays steps, signals, invariants, checks, ids. "
            "Optional numeric time_ns and cycle. Validate once, submit only on PASS."))
        parser.parse_args(argv[1:])
        return repair()
    if argv in ([], ["-h"], ["--help"]):
        print("Additional commands: focus REGEX [paths ...] or repair < JSON. Use command --help for fields.", flush=True)
    return common.main(argv)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except FileExistsError:
        sys.exit("operation already requested; check prior result")
    except (ValueError, OverflowError, KeyError, OSError, re.error) as exc:
        sys.exit(str(exc))
