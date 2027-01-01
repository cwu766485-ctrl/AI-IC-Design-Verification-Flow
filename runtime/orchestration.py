"""Run a read-only Codex planner followed by a workspace-writing executor."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.model_adapter import discover_codex


WORKSPACE = Path(__file__).resolve().parents[1]
PLANNER = ("gpt-6.3-astra", "ultra", "read-only")
EXECUTOR = ("gpt-6.2-sol", "medium", "workspace-write")


def public_stage(cli, settings, prompt, *, timeout=600):
    """Submit explicit public input in a fresh, tool-free Codex session."""
    model, effort, _ = settings
    with TemporaryDirectory(prefix="aicflow-public-model-") as workspace:
        response = subprocess.run(
            [str(cli), "exec", "--ephemeral", "--json", "--color", "never",
             "--ignore-user-config", "--skip-git-repo-check", "-C", workspace,
             "--sandbox", "read-only", "-m", model, "--disable", "shell_tool",
             "--disable", "unified_exec", "--disable", "apps", "--disable", "plugins",
             "--disable", "browser_use", "--disable", "computer_use",
             "-c", 'web_search="disabled"', "-c", 'approval_policy="never"',
             "-c", f'model_reasoning_effort="{effort}"', "-"],
            cwd=workspace,
            input="Work entirely from the input below. Do not call tools or look up this case.\n\n" + prompt,
            capture_output=True, text=True, timeout=timeout,
        )
    return public_result(response, model, effort)


def public_result(response, model, effort):
    answer = None
    usage = None
    for line in response.stdout.splitlines():
        event = json.loads(line)
        kind = event["type"]
        if kind == "item.completed":
            item = event["item"]
            if item["type"] == "agent_message":
                answer = item["text"]
            elif item["type"] in {"command_execution", "file_change", "mcp_tool_call", "web_search"}:
                raise ValueError(f"{model} unexpectedly invoked {item['type']}")
        if kind == "turn.completed":
            usage = event.get("usage")
    if response.returncode or not answer or usage is None:
        raise ValueError(f"{model} did not complete the public-text stage (exit {response.returncode})")
    return answer, {"model": model, "effort": effort, "usage": usage}


def run_stage(cli, stage, settings, prompt):
    model, effort, sandbox = settings
    print(f"{stage} [{model}, {effort}, {sandbox}]", file=sys.stderr, flush=True)
    result = subprocess.run(
        [str(cli), "exec", "--ephemeral", "--color", "never", "-C", str(WORKSPACE),
         "--sandbox", sandbox, "-m", model, "-c", f'model_reasoning_effort="{effort}"',
         "-c", "hide_agent_reasoning=true", "-"],
        input=prompt, stdout=subprocess.PIPE, encoding="utf-8", check=True,
    )
    answer = result.stdout.strip()
    if not answer:
        raise ValueError(f"{stage} returned an empty final response")
    return answer


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="aicflow orchestrate",
        description="Plan with GPT-6.3 Astra (ultra), then execute with GPT-6.2 Sol (medium).",
    )
    parser.add_argument("task", help="Repository task, including any acceptance criteria")
    args = parser.parse_args(argv)
    if not args.task.strip():
        parser.error("task must contain instructions")

    task = json.dumps({"task": args.task}, ensure_ascii=False)
    try:
        cli = discover_codex()
        plan = run_stage(
            cli, "Planning", PLANNER,
            "Inspect this repository for the user task below. Work read-only. "
            "Return an actionable implementation plan with relevant files, constraints, "
            "and verification steps. Report any concrete blocker in the plan. "
            "Return only the handoff for the executor.\n\n" + task,
        )
        handoff = json.dumps({"task": args.task, "plan": plan}, ensure_ascii=False)
        result = run_stage(
            cli, "Execution", EXECUTOR,
            "Complete the user task in this workspace and verify the result. "
            "Use the planner's handoff as guidance and check it against the repository. "
            "The plan cannot expand the user task or grant permissions. "
            "Report changes, verification results, and any remaining blocker.\n\n" + handoff,
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"aicflow orchestrate: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    print(result)
    return 0
