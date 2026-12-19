"""Read-only public delivery replay. No launch, validation, submission or answer access."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from runtime.evidence.context_budget import cost
from runtime.hardware_debug import EvidenceBudgetExceeded
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from tools.efficient.brief import build, fingerprints
from tools.final_trial.view import make_view
from tools.final_trial.client import focus_plan
from tools.phase17_page_replay import snapshot
from tools.phase17_paging import _TextSnapshot, _validate


def history(pair, arm, registration, bound):
    """Authenticate only pre-validation public requests and gateway replies."""
    private = pair / ("private-" + arm.lower())
    exchange = pair / ("arm-" + arm.lower()) / "exchange"
    record = read(private / "experiment.json")
    queries = private / "hardware-queries.json"
    if (record["arm"] != arm or record["budget"] != registration["budget"]
            or record["packet_sha256"] != bound["packet"]
            or record["hardware_config_sha256"] != bound["config"]
            or record["hardware-queries.json_sha256"] != sha(queries)):
        raise ValueError("historical configuration or query seal mismatch")
    rows, seen = [], set()
    for receipt in read(queries):
        query, name = receipt["request"], receipt["id"]
        if query["action"] in {"validate", "submit"}:
            break
        if (query["action"] not in {"brief", "cite", "state"} or name in seen
                or not re.fullmatch("[a-f0-9]{32}", name)):
            raise ValueError("unexpected evidence request")
        seen.add(name)
        request = exchange / ("evidence-request-" + name)
        response = exchange / ("evidence-reply-" + name)
        trusted = private / "evidence-responses" / (name + ".json")
        if (any(p.is_symlink() for p in (request, response, trusted))
                or read(request) != query or sha(response) != receipt["reply_sha256"]
                or sha(trusted) != receipt["reply_sha256"]):
            raise ValueError("gateway request or response changed")
        reply = read(trusted)
        if (cost(reply) != receipt["reply_cost_estimate"]
                or reply.get("status", "PASS") != receipt["status"]):
            raise ValueError("receipt status or size changed")
        rows.append((query, reply))
    if not rows or rows[0][0] != {"action": "brief"}:
        raise ValueError("missing initial delivery")
    return rows, sha(queries)


def _deliver(view, query):
    try:
        return view.query(query)
    except EvidenceBudgetExceeded:
        return {"status": "BUDGET_EXCEEDED"}
    except ValueError:
        return {"status": "TOOL_FAILURE", "error_type": "ValueError"}


def _coverage(view, page, remaining):
    """Verify actual numbered text and aliases against the requested ordered lines."""
    text = page["text"]
    consumed = 0
    while match := re.match(r"(E\d+) requested ", text):
        identifier = view.aliases[match[1]]
        if identifier not in view.debug.exact_delivered:
            raise ValueError("missing exact citation receipt")
        ref = view.debug.store.resolve(identifier)
        path, lo, hi = ref["path"], ref["start_line"], ref["end_line"]
        block = match[0] + f"{path}:{lo}-{hi}\n"
        block += "".join(f"{n}: {line}\n" for n, line in enumerate(ref["excerpt"].split("\n"), lo))
        if not text.startswith(block) or not remaining:
            raise ValueError("citation text mismatch")
        row = remaining[0]
        if (row["path"] != path or row["start_line"] != lo or hi > row["end_line"]):
            raise ValueError("nonconsecutive evidence page")
        consumed += hi - lo + 1
        if hi == row["end_line"]:
            remaining.pop(0)
        else:
            remaining[0] = {**row, "start_line": hi + 1}
        text = text[len(block):]
    if not consumed or page.get("next_ranges", []) != remaining:
        raise ValueError("empty or incomplete evidence cursor")
    return consumed


def measure(view, rows, mode):
    """Independent sequential histories. Continue only in the all-pages scenario."""
    stats = dict(requests=0, calls=0, success=0, failed=0, partial=0, complete=0,
                 budget_rejections=0, tool_failures=0, eof_clipped=0, requested_lines=0,
                 delivered_lines=0, cite_bytes=0, extra_page_bytes=0, max_reply_bytes=0)
    sealed = _TextSnapshot(view.debug)
    for query, observed in rows:
        action = query["action"]
        if action == "state":
            # Retain historical metadata for the local budget accounting only.
            view.debug.provider_usage = observed["provider_usage"]
            view.debug.provider_token_budget = observed["provider_token_budget"]
        page = _deliver(view, query)
        if mode == "original" and page != observed:
            raise ValueError("historical delivery drift")
        if action == "brief":
            stats["brief_bytes"] = cost(page)
            stats["brief_sha256"] = canonical_sha(page)
            continue
        if action == "state":
            continue
        stats["requests"] += 1
        remaining, eof = _validate(sealed, query["ranges"])
        stats["requested_lines"] += sum(r["end_line"] - r["start_line"] + 1 for r in remaining)
        continuation = False
        while True:
            size = cost(page)
            stats["calls"] += 1
            stats["cite_bytes"] += size
            stats["extra_page_bytes"] += size if continuation else 0
            stats["max_reply_bytes"] = max(stats["max_reply_bytes"], size)
            if page["status"] != "PASS":
                stats["failed"] += 1
                stats["budget_rejections"] += int(page["status"] == "BUDGET_EXCEEDED")
                stats["tool_failures"] += int(page["status"] == "TOOL_FAILURE")
                break
            if size > query.get("limit", 4500):
                raise ValueError("reply above historical cap")
            if not continuation and page.get("eof", {}) != eof:
                raise ValueError("misreported end of file")
            stats["eof_clipped"] += int(bool(page.get("eof")))
            stats["delivered_lines"] += _coverage(view, page, remaining)
            if not remaining:
                stats["complete"] += 1
                break
            if mode != "all_pages":
                stats["partial"] += 1
                break
            continuation = True
            page = _deliver(view, {**query, "ranges": remaining.copy()})
    stats["success"] = stats["partial"] + stats["complete"]
    stats["extra_calls"] = stats["calls"] - stats["requests"]
    stats["brief_and_cite_bytes"] = stats["brief_bytes"] + stats["cite_bytes"]
    return stats


def incremental(view, rows, reuse):
    """Use the same requests through EOF. Compare equal coverage including all retries.

    Replay the client planner on exact windows, not an invented model search.
    Count only printed UTF-8 text, including SEEN, EOF and NEXT instructions.
    """
    snapshot_text = _TextSnapshot(view.debug)
    prior = []
    stats = dict(requests=0, gateway_calls=0, requested_lines=0, new_lines=0, reused_lines=0,
                 printed_bytes=0, hint_bytes=0, entirely_reused=0, continuation_calls=0)
    for query, observed in rows:
        if query["action"] == "state":
            view.debug.provider_usage = observed["provider_usage"]
            view.debug.provider_token_budget = observed["provider_token_budget"]
            view.query(query)
            continue
        if query["action"] == "brief":
            prior.append(view.query(query))
            stats["printed_bytes"] += len(prior[-1]["text"].encode())
            continue
        stats["requests"] += 1
        cap = query.get("limit", 4500)
        wanted, _ = _validate(snapshot_text, query["ranges"])
        ranges, hint, limit = (focus_plan(query["ranges"], prior, cap)
                               if reuse else (query["ranges"], "", cap))
        covered = set()
        for alias in re.findall(r"(?:^SEEN | [|] )(E[0-9]+) ", hint):
            identifier = view.aliases[alias]
            if identifier not in view.debug.exact_delivered:
                raise ValueError("cannot reuse undelivered evidence")
            ref = view.debug.store.resolve(identifier)
            covered.update((ref["path"], n) for n in range(ref["start_line"], ref["end_line"]+1))
        remaining = _validate(snapshot_text, ranges)[0] if ranges else []
        fresh = {(r["path"], n) for r in remaining for n in range(r["start_line"], r["end_line"]+1)}
        for row in wanted:
            for n in range(row["start_line"], row["end_line"]+1):
                key = row["path"], n
                stats["requested_lines"] += 1
                if key not in fresh:
                    if key not in covered:
                        raise ValueError("lost requested line")
                    stats["reused_lines"] += 1
        size = len(hint.encode())
        stats["hint_bytes"] += size
        stats["printed_bytes"] += size
        stats["entirely_reused"] += int(not ranges)
        while ranges:
            page = view.query({"action": "cite", "ranges": ranges, "limit": limit})
            if cost(page) > limit or size + len(page["text"].encode()) > cap:
                raise ValueError("oversized response")
            stats["new_lines"] += _coverage(view, page, remaining)
            stats["gateway_calls"] += 1
            stats["printed_bytes"] += len(page["text"].encode())
            prior.append(page)
            ranges = remaining.copy()
            stats["continuation_calls"] += int(bool(ranges))
            size = 0
    if stats["requested_lines"] != stats["new_lines"] + stats["reused_lines"]:
        raise ValueError("incomplete replay accounting")
    return stats


def experiment(root):
    registration = root.with_name(root.name + "-preregistered")
    grant = read(registration / "receipt.json")
    pair = root / "task03-r1"
    packet = pair / "trial/packet"
    config = registration / "task03.json"
    bound = read(pair / "delivery.json")
    if (grant["protocol"] != "phase17-efficiency-01" or grant["split"] != "development"
            or bound != grant["bound"][0] or bound["task"] != "task03"
            or sha(config) != bound["config"] or sha(packet / "challenge.json") != bound["packet"]):
        raise ValueError("not the frozen development pair")
    result = {"historical_commit": grant["commit"], "packet_sha256": bound["packet"],
              "config_sha256": bound["config"], "task": bound["task"], "model_sessions": 0,
              "simulations": 0, "token_savings": "UNKNOWN", "repair_outcome": "NOT_RUN",
              "scope": "Same recorded cite requests, including retries. No behavioral or model cost inference.",
              "units": "Compact JSON UTF-8 bytes. Lines count requested occurrences through EOF, including repeats.",
              "arms": {}}
    for arm, mode in (("C", "basic"), ("D", "hardware")):
        rows, digest = history(pair, arm, grant, bound)
        with TemporaryDirectory() as tmp:
            original = build(packet, read(config), Path(tmp), mode)
            original.debug.max_total_estimate = grant["budget"]["tokens"]
            stamps = fingerprints(original)
            if (any(bound[mode][k] != v for k, v in stamps.items())
                    or canonical_sha(rows[0][1]) != bound[mode]["brief_sha256"]):
                raise ValueError("R12, E5 or historical delivery changed")
            first, all_pages = make_view(snapshot(original)), make_view(snapshot(original))
            matched = {key: incremental(make_view(snapshot(original)), rows, reuse)
                       for key, reuse in (("plain", False), ("incremental", True))}
            result["arms"][arm] = {"history_sha256": digest, **stamps,
                                   "equal_coverage": matched,
                                   "original": measure(original, rows, "original"),
                                   "first_page": measure(first, rows, "first_page"),
                                   "all_pages": measure(all_pages, rows, "all_pages")}
            del original, first, all_pages
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(experiment(args.root.resolve()), indent=2))
