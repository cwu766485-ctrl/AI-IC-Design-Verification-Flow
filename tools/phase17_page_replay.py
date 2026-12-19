"""Isolated one-step counterfactual on recorded cite requests. Never launches models."""
import argparse
from copy import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.evidence.context_budget import cost
from runtime.hardware_debug import EvidenceBudgetExceeded
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from tools.efficient.brief import build
from tools.phase17_paging import PagingView
from tools.phase17_cd import check_response


def snapshot(view):
    # Share immutable analysis only. Do not advance the real alias numbering
    # when replaying the hypothetical response to a rejected request.
    debug = copy(view.debug)
    debug.store = copy(debug.store)
    debug.store.references = debug.store.references.copy()
    for attr in ("delivered", "exact_delivered", "sent", "exact_ranges"):
        setattr(debug, attr, copy(getattr(debug, attr)))
    other = PagingView(debug, view.first)
    other.aliases = view.aliases.copy()
    return other


def replay(view, private, rows):
    counts = {"requests":0, "original_ok":0, "pages_returned":0, "unchanged_ok":0,
              "budget_rejections":0, "invalid_ranges":0, "partial":0, "eof":0,
              "max_page_bytes":0, "original_reply_bytes":0, "hypothetical_reply_bytes":0}
    for row in rows:
        query = row["request"]
        action = query["action"]
        if action == "brief":
            if canonical_sha(view.query(query)) != check_response(private, row):
                raise ValueError("changed initial evidence")
            continue
        if action in {"validate", "submit"}:
            break
        if action == "state":
            view.query(query)
            continue
        if action != "cite":
            raise ValueError("unsupported history before a point query")
        counts["requests"] += 1
        counts["original_reply_bytes"] += row["reply_cost_estimate"]
        page = snapshot(view).query(query)
        size = cost(page)
        if size > query.get("limit",4500) or not page["text"].strip():
            raise ValueError("nonconforming page")
        counts["max_page_bytes"] = max(counts["max_page_bytes"],size)
        counts["hypothetical_reply_bytes"] += size
        counts["pages_returned"] += 1
        counts["partial"] += int(bool(page.get("next_ranges")))
        counts["eof"] += int(bool(page.get("eof")))
        try:
            original = view.query(query)
        except EvidenceBudgetExceeded:
            if row["status"] != "BUDGET_EXCEEDED":
                raise ValueError("original request budget changed")
            counts["budget_rejections"] += 1
        except ValueError:
            if row["status"] != "TOOL_FAILURE":
                raise ValueError("original failure changed")
            counts["invalid_ranges"] += 1
        else:
            if canonical_sha(original) != check_response(private, row):
                raise ValueError("original delivery drift")
            counts["original_ok"] += 1
            counts["unchanged_ok"] += int(original == page)
    return counts


def experiment(root):
    summary = read(root/"campaign-summary.json")
    tasks = {t["challenge_id"]:t for t in read(root/"tasks.json") if t["split"] == "development"}
    output = []
    for attempt in summary["attempts"]:
        task, arm = attempt["task"], attempt["arm"]
        row = tasks[task]
        pair = root/(task+"-r1")
        private = pair/("private-"+arm.lower())
        history = private/"hardware-queries.json"
        if not history.exists():
            continue
        receipt = read(private/"experiment.json")
        if (sha(history)!=receipt["hardware-queries.json_sha256"]
                or sha(row["hardware_config"])!=receipt["hardware_config_sha256"]
                or sha(pair/"trial/packet/challenge.json")!=receipt["packet_sha256"]):
            raise ValueError("input or history drift")
        with TemporaryDirectory() as tmp:
            view = build(pair/"trial/packet", read(row["hardware_config"]), Path(tmp),
                         {"C":"basic","D":"hardware"}[arm])
            view.debug.max_total_estimate = receipt["budget"]["tokens"]
            stats = replay(view, private, read(history))
            output.append({"task": task, "arm": arm, **stats})
            del view
    return {"rows":output, "model_sessions":0, "token_savings":"UNKNOWN",
            "scope":"one response per historical cite request with its actual prior state, no automatic next page"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    print(json.dumps(experiment(parser.parse_args().root.resolve()),indent=2))
