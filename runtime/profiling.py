"""Offline and live profiling of observable Codex tool traffic.

Read ranges are conservative observations of simple commands against frozen
public inputs. Arbitrary shell programs, search results and pipeline filters
cannot be reconstructed from JSONL alone.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shlex

from runtime.telemetry import Budget, Telemetry


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_ranges(command, root):
    """Recognize literal cat/nl/head/tail and sed line-range reads."""
    try:
        words = shlex.split(command)
        if len(words) == 3 and words[1] == "-lc":
            command = words[2]
    except ValueError:
        return []
    ranges = []
    for line in command.splitlines():
        try:
            args = shlex.split(line)
        except ValueError:
            continue
        if not args or args[0] not in {"cat", "nl", "head", "tail", "sed"}:
            continue
        if any(x in line for x in ("$", "`", ">", "&&", "||", ";", "*", "{")):
            continue
        parts = line.split("|")
        if len(parts) > 2:
            continue
        try:
            args = shlex.split(parts[0])
            selector = shlex.split(parts[1]) if len(parts) == 2 else args
        except ValueError:
            continue
        if len(parts) == 2 and (args[0] not in {"cat", "nl"} or
                                not selector or selector[0] not in {"sed", "head", "tail"}):
            continue
        mode = selector[0]
        bounds = None
        if mode == "sed":
            match = re.fullmatch(r"(\d+)(?:,(\d+))?p", selector[2]) if len(selector) >= 3 and selector[1] == "-n" else None
            if not match:
                continue
            bounds = (int(match[1]), int(match[2] or match[1]))
        elif mode in {"head", "tail"}:
            if len(selector) >= 3 and selector[1] == "-n" and selector[2].isdigit():
                bounds = int(selector[2])
            elif len(selector) >= 2 and re.fullmatch(r"-\d+", selector[1]):
                bounds = int(selector[1][1:])
            elif len(selector) >= 2 and selector[1].startswith("-"):
                continue
            else:
                bounds = 10
        elif mode == "cat" and any(x.startswith("-") for x in args[1:]):
            continue
        elif mode == "nl" and any(x.startswith("-") for x in args[1:] if x != "-ba"):
            continue
        for name in args[1:]:
            if not name.startswith("bundle/input/"):
                continue
            path = root / name.removeprefix("bundle/input/")
            if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                continue
            try:
                lines = path.read_bytes().splitlines(keepends=True)
            except OSError:
                continue
            start, end = 1, len(lines)
            if mode == "sed":
                start, end = bounds[0], min(end, bounds[1])
            elif mode == "head":
                end = min(end, bounds)
            elif mode == "tail":
                start = max(1, end - bounds + 1)
            if 1 <= start <= end:
                ranges.append((name, start, end, [len(x) for x in lines[start-1:end]]))
    return ranges


class Profile:
    def __init__(self, root):
        self.root = Path(root)
        self.tools = {}
        self.seen = set()
        self.turns = 0
        self.usage_turns = 0

    def consume(self, event):
        kind = event.get("type")
        if kind == "turn.started":
            self.turns += 1
        elif kind == "turn.completed" and event.get("usage"):
            self.usage_turns += 1
        if kind not in {"item.started", "item.completed"}:
            return
        item = event.get("item", {})
        if item.get("type") not in {"command_execution", "file_change", "mcp_tool_call",
                                    "web_search", "dynamic_tool_call", "collab_tool_call"}:
            return
        identifier = item.get("id")
        if identifier is None:
            return
        row = self.tools.setdefault(identifier, {"id": identifier, "type": item["type"], "status": "started"})
        if kind != "item.completed" or row["status"] == "completed":
            return
        row.update(status="completed", exit_code=item.get("exit_code"))
        output = item.get("aggregated_output")
        if output is None and item.get("result") is not None:
            output = json.dumps(item["result"], ensure_ascii=False)
        row["output_characters"] = len(output) if isinstance(output, str) else None
        row["output_bytes"] = len(output.encode()) if isinstance(output, str) else None
        row["read_ranges"] = []
        row["repeat_read_bytes"] = 0
        row["new_read_bytes"] = 0
        row["read_observation"] = "not_available"
        if item.get("exit_code") == 0 and item.get("type") == "command_execution":
            observed = read_ranges(item.get("command", ""), self.root)
            row["read_observation"] = "literal_ranges" if observed else "no_literal_ranges"
            for path, start, end, lengths in observed:
                row["read_ranges"].append({"path": path, "start_line": start, "end_line": end})
                for number, size in enumerate(lengths, start):
                    key = path, number
                    field = "repeat_read_bytes" if key in self.seen else "new_read_bytes"
                    row[field] += size
                    self.seen.add(key)
        # Local approximation of tool output exposure, not provider token usage.
        row["output_token_estimate"] = (row["output_bytes"] + 3) // 4 if row["output_bytes"] is not None else None

    def record(self):
        keys = ("output_characters", "output_bytes", "repeat_read_bytes", "new_read_bytes", "output_token_estimate")
        rows = list(self.tools.values())
        totals = {key: sum(row.get(key) or 0 for row in rows) for key in keys}
        totals["new_read_token_estimate"] = (totals["new_read_bytes"] + 3) // 4
        return {"schema_version": 1, "tools": rows, "totals_observed": totals,
                "model_turns_started": self.turns, "usage_turns_reported": self.usage_turns,
                "model_calls": "UNKNOWN", "read_coverage": "literal_successful_public_reads_only",
                "token_estimator": "ceil(UTF8 bytes / 4), tool output only",
                "unknown_output_tools": sum(row.get("output_bytes") is None for row in rows)}


def replay(normalized, roots_parent):
    rows = []
    sessions = set()
    for source in normalized["rows"]:
        pair = Path(roots_parent) / source["cohort"] / f"{source['challenge_id']}-r{source['repeat']}"
        arm = source["arm"].lower()
        private = pair / f"private-{arm}"
        receipt = json.loads((private / "experiment.json").read_text())
        events_path = private / "events.jsonl"
        if sha(events_path) != receipt["events.jsonl_sha256"]:
            raise ValueError("event digest mismatch")
        bundle = pair / f"arm-{arm}/bundle"
        profile = Profile(bundle / "input")
        telemetry = Telemetry(Budget(**receipt["budget"]))
        for line in events_path.read_text().splitlines():
            if line.strip():
                event = json.loads(line)
                telemetry.consume(event)
                profile.consume(event)
        for name in {name for name, _ in profile.seen}:
            relative = name.removeprefix("bundle/")
            if sha(bundle / relative) != receipt["bundle_hashes"].get(relative):
                raise ValueError(f"profile source digest mismatch: {relative}")
        measured = telemetry.record(receipt["wall_clock_seconds"])
        for key in ("session_id", "input_tokens", "output_tokens", "cached_input_tokens", "tool_calls"):
            if measured[key] != receipt[key]:
                raise ValueError(f"receipt mismatch: {key}")
        if receipt["session_id"] in sessions or receipt["session_id"] != source["session_id"]:
            raise ValueError("session mismatch")
        sessions.add(receipt["session_id"])
        rows.append({"challenge_id": source["challenge_id"], "cohort": source["cohort"],
                     "repeat": source["repeat"], "arm": source["arm"], "session_id": receipt["session_id"],
                     "status": receipt["status"], "reason": receipt.get("reason"),
                     "budget": receipt["budget"], "budget_violation": receipt.get("budget_violation"),
                     "provider_usage": {key: receipt[key] for key in ("input_tokens", "cached_input_tokens", "output_tokens")},
                     "eda_runtime_seconds": receipt["eda_runtime_seconds"],
                     "wall_clock_seconds": receipt["wall_clock_seconds"], **profile.record()})
    return {"schema_version": 1, "sessions": len(sessions), "statuses": dict(Counter(r["status"] for r in rows)), "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("normalized", type=Path)
    parser.add_argument("--roots-parent", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = replay(json.loads(args.normalized.read_text()), args.roots_parent)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)


if __name__ == "__main__":
    main()
