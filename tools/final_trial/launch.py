"""The isolated C/D launcher. No standalone model dispatch without a one-use ticket."""
from contextlib import contextmanager
from pathlib import Path
import sys
from unittest.mock import patch

from runtime import agent_launcher, hardware_gateway
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from tools.efficient import launch as original
from tools.efficient.brief import build as build_raw
from tools.final_trial.view import make_view

CLIENT = Path(__file__).with_name("client.py")
COMMON = original.CLIENT
PROMPT = """Independently repair the RTL using only bundle/input and ./aicflow.
Never change inputs, DV, assertions or simulation controls. No other sessions,
hidden data or external services. Minimize cost. Aim for 3-6 shell commands,
under 8k characters printed total. No file dumps or duplicate reads.
1. Run ./aicflow start once and wait. It performs mandatory VCS reproduction
(PASS = reproduced) and returns citable evidence. If ranked, start at #1.
Verify the hypothesis against the spec and surrounding guards, drivers, reset
and alternate paths. The observed failure time does not establish a cause.
2. For citable source use ./aicflow focus 'symbol|guard' source/path -C 3
[--hits 6 --limit 3200]. Combine related names in ONE regex. Without a path
it searches source/. Use ./aicflow lines PATH:START-END ... for exact ranges.
SEEN points to prior E IDs. Only follow NEXT or reread if needed.
3. Submit ONE ./aicflow repair <<'JSON' heredoc with this flat JSON structure
{"edits":[{"path":"source/...","old":"exact unique text","new":"replacement"}],
"class":"fault type","module":"name","signal":"name","cause":"specific root cause",
"steps":["cause","propagation","failure"],"signals":["name"],"invariants":["..."],
"checks":["..."],"fix":"...","ids":["E1","E2"],"confidence":0.9,"time_ns":123}
Use real values, cite log and RTL, include observed time_ns and cycle only if known.
This generates the diff and diagnosis, validates ONCE and submits on PASS.
Stop immediately on PATCH_SUBMITTED. If no safe repair submit a non-repair
status. The generic API below is fallback only. Do not repeat those steps.
"""


def build(*args):
    return make_view(build_raw(*args))


class Gateway(original.Gateway):
    def __init__(self, packet, analysis_config, regression, workspace, private, telemetry, replay, *, mode):
        common = Path(workspace) / "common_client.py"
        with common.open("xb") as stream:
            stream.write(COMMON.read_bytes())
        common.chmod(0o400)
        super().__init__(packet, analysis_config, regression, workspace, private, telemetry, replay, mode=mode)


@contextmanager
def delivery():
    # Pending.prepare can run after __init__ returns, so retain the adapter
    # until the isolated launcher (or offline probe) has joined the worker.
    with patch.multiple(original, CLIENT=CLIENT, build=build):
        yield


def consume(private, argv):
    ticket = private.parent / (private.name + ".ticket")
    expected = {"argv": canonical_sha(argv), "launcher": sha(__file__),
                "client": sha(CLIENT), "common": sha(COMMON)}
    if read(ticket) != expected:
        raise ValueError("unregistered dispatch")
    with ticket.with_suffix(".started").open("x") as out:
        out.write(sha(ticket))


def main():
    private = Path(sys.argv[sys.argv.index("--private")+1]).resolve()
    consume(private, sys.argv[1:])
    with (delivery(), patch.object(hardware_gateway, "HardwareGateway", Gateway),
          patch.object(agent_launcher, "prompt", lambda arm: PROMPT)):
        return agent_launcher.main()


if __name__ == "__main__":
    raise SystemExit(main())
