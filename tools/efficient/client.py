#!/usr/bin/env python3.12
"""Standalone public-input client copied to each isolated workspace."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent
INPUT = ROOT / "bundle" / "input"
EXCHANGE = ROOT / "exchange"
LEGACY = {"analyze", "evidence", "expand", "validate", "submit", "investigate", "batch", "state", "estimate"}


def send(request):
    data = json.dumps(request, separators=(",", ":"))
    if len(data.encode()) > 16384:
        raise ValueError("request exceeds gateway limit; use fewer ranges")
    key = uuid.uuid4().hex
    pending = EXCHANGE / ("pending-" + key)
    with pending.open("x") as stream:
        stream.write(data)
    os.rename(pending, EXCHANGE / ("evidence-request-" + key))
    return EXCHANGE / ("evidence-reply-" + key)


def wait(path):
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        try:
            # Replay receipts may still be in the process of being written.
            return json.loads(path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            time.sleep(.1)
    raise ValueError("trusted runtime request timeout")


def show(reply, limit=None):
    if isinstance(reply.get("text"), str):
        text = reply["text"]
        if limit is not None and len(text.encode()) > limit:
            raise ValueError("gateway response exceeds text limit")
        sys.stdout.write(text)
        if not text.endswith("\n") and (limit is None or len(text.encode()) < limit):
            print()
        return int(reply.get("status", "PASS") != "PASS")
    print(json.dumps(reply, ensure_ascii=False))
    return 1


def start():
    # Queue both requests before waiting. A second start must not consume the
    # simulation reserved for validating the patch.
    marker = EXCHANGE / "client-start"
    with marker.open("x"):
        pass
    replay = EXCHANGE / "request-1"
    if not replay.exists():
        os.close(os.open(replay, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    brief = send({"action": "brief"})
    receipt = wait(EXCHANGE / "reply-1.json")
    print("replay", receipt["status"], "compile", receipt.get("compile", "UNKNOWN"))
    return show(wait(brief)) or int(receipt["status"] != "PASS")


def submit(request):
    # Also cover submissions via the original JSON interface. A timed-out
    # request may already have committed, so never resubmit it automatically.
    marker = EXCHANGE / "client-submission"
    with marker.open("x"):
        pass
    reply = wait(send(request))
    if reply.get("status") != request.get("status") and reply.get("status") in {"TOOL_FAILURE", "BUDGET_EXCEEDED"}:
        marker.unlink()
    return reply


def save(name, data):
    out = ROOT / "output"
    if out.resolve() != out:
        raise ValueError("output directory cannot be a symlink")
    pending = out / ("pending-" + uuid.uuid4().hex)
    with pending.open("xb") as stream:
        stream.write(data)
    os.replace(pending, out / name)


def finish(read_stdin):
    if (EXCHANGE / "client-submission").exists():
        raise ValueError("submission already requested")
    if read_stdin:
        diagnosis = sys.stdin.buffer.read(100001)
        if len(diagnosis) > 100000 or not isinstance(json.loads(diagnosis), dict):
            raise ValueError("expected a diagnosis JSON object up to 100000 bytes")
    with (EXCHANGE / "client-finish").open("x"):
        if read_stdin:
            save("diagnosis.json", diagnosis)
    result = wait(send({"action": "validate"}))
    print(json.dumps(result, ensure_ascii=False))
    if result.get("status") != "PASS":
        return 1
    reply = submit({"action": "submit", "status": "PATCH_SUBMITTED"})
    print(json.dumps(reply, ensure_ascii=False))
    return int(reply.get("status") != "PATCH_SUBMITTED")


def public(name):
    if not isinstance(name, str) or not name or any(ord(c) < 32 for c in name):
        raise ValueError("invalid public input path")
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts or INPUT.resolve() != INPUT:
        raise ValueError("path must stay inside bundle/input")
    if rel.parts[:2] == ("bundle", "input"):
        rel = rel.relative_to("bundle/input")
    for path in (INPUT / rel, INPUT / "source" / rel):
        if path.resolve() != path:
            raise ValueError("links are not public inputs")
        if path.exists():
            return path
    raise ValueError(f"missing public input: {name}")


def patch():
    changes = json.load(sys.stdin)
    if not isinstance(changes, list) or not changes:
        raise ValueError("expected nonempty JSON array of path/old/new replacements")
    original, changed = {}, {}
    for entry in changes:
        if not isinstance(entry, dict) or set(entry) != {"path", "old", "new"}:
            raise ValueError("each edit needs path, old and new")
        path = public(entry["path"])
        if (not path.is_relative_to(INPUT / "source") or not path.is_file()
                or path.suffix.lower() not in {".v", ".sv", ".vh", ".svh", ".vhd", ".vhdl"}):
            raise ValueError("patch requires a public HDL source")
        before, after = entry["old"], entry["new"]
        if (not isinstance(before, str) or not isinstance(after, str)
                or not before or before == after or "\0" in before + after):
            raise ValueError("expected a nonempty original and a distinct replacement")
        if path not in original:
            original[path] = changed[path] = path.read_bytes().decode()
        text = changed[path]
        if text.find(before) < 0 or text.find(before) != text.rfind(before):
            raise ValueError(f"{entry['path']}: old must match exactly once")
        changed[path] = text.replace(before, after, 1)
    output = []
    for path in sorted(original):
        name = path.relative_to(INPUT / "source").as_posix()
        for line in difflib.unified_diff(original[path].splitlines(True), changed[path].splitlines(True),
                                         "a/" + name, "b/" + name):
            output.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    data = "".join(output).encode()
    if not 0 < len(data) <= 500000:
        raise ValueError("empty or oversized candidate diff")
    save("candidate.diff", data)
    print(f"output/candidate.diff ({len(data)} bytes)")
    return 0


def matches(pattern, paths):
    regex = re.compile(pattern)
    seen = set()
    for base in paths:
        files = sorted(base.rglob("*")) if base.is_dir() else [base]
        for path in files:
            if path in seen or path.is_symlink() or not path.is_file() or path.resolve() != path:
                continue
            seen.add(path)
            if path.suffix.lower() in {".vcd", ".fst", ".fsdb", ".vpd"}:
                continue
            with path.open("rb") as stream:
                if b"\0" in stream.read(8192):
                    continue
                stream.seek(0)
                for n, raw in enumerate(stream, 1):
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    if regex.search(line):
                        yield f"{path.relative_to(INPUT)}:{n}:{line}\n"


def search(args):
    paths = [public(name) for name in args.paths or ["."]]
    remaining = args.limit
    for match in matches(args.regex, paths):
        raw = match.encode()
        sys.stdout.write(raw[:remaining].decode(errors="ignore"))
        remaining -= len(raw)
        if remaining <= 0:
            break
    return int(remaining == args.limit)


def lines(args):
    ranges = []
    local = []
    for value in args.ranges:
        part = re.fullmatch(r"(.+):(\d+)(?:-(\d+))?", value)
        if not part:
            raise ValueError("use PATH:START-END")
        path = public(part[1])
        start_line, end_line = int(part[2]), int(part[3] or part[2])
        if not path.is_file() or not 1 <= start_line <= end_line:
            raise ValueError("invalid file or range")
        if path == INPUT / "challenge.json":
            text = path.read_text().splitlines()
            if end_line > len(text):
                raise ValueError("range exceeds challenge.json")
            local.extend(f"challenge.json:{n}:{text[n-1]}\n" for n in range(start_line, end_line + 1))
        else:
            ranges.append({"path": str(path.relative_to(INPUT)), "start_line": start_line, "end_line": end_line})
    prefix = "".join(local)
    remaining = args.limit - len(prefix.encode())
    if remaining < int(bool(ranges)):
        raise ValueError("challenge.json exceeds text limit; request fewer lines")
    sys.stdout.write(prefix)
    if not ranges:
        return 0
    return show(wait(send({"action": "cite", "ranges": ranges, "limit": remaining})), remaining)


def main(argv):
    parser = argparse.ArgumentParser(prog="aicflow")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("start", help="request original replay and public brief")
    commands.add_parser("patch", help="read an array of path/old/new edits on stdin")
    done = commands.add_parser("finish", help="validate once, then submit only on PASS")
    done.add_argument("--stdin", action="store_true", help="read diagnosis JSON on stdin")
    read = commands.add_parser("lines", help="cite public PATH:START-END ranges")
    read.add_argument("ranges", nargs="+")
    find = commands.add_parser("find", help="search public text for a regular expression")
    find.add_argument("regex")
    find.add_argument("paths", nargs="*")
    for cmd in (read, find):
        cmd.add_argument("--limit", type=int, default=4500, help="combined UTF-8 byte limit")
    for action in sorted(LEGACY):
        commands.add_parser(action).add_argument("request", nargs="?", default="{}")
    args = parser.parse_args(argv)
    if getattr(args, "limit", 1) < 1:
        parser.error("--limit must be positive")
    if args.action == "start":
        return start()
    if args.action == "finish":
        return finish(args.stdin)
    if args.action == "patch":
        return patch()
    if args.action == "find":
        return search(args)
    if args.action == "lines":
        return lines(args)
    request = json.loads(args.request)
    if not isinstance(request, dict):
        raise ValueError("expected a JSON object")
    request["action"] = args.action
    reply = submit(request) if args.action == "submit" else wait(send(request))
    print(json.dumps(reply, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except FileExistsError:
        sys.exit("operation already requested; check prior result")
    except (ValueError, OSError, re.error) as exc:
        sys.exit(str(exc))
