"""One authorized isolated launcher child. All model and VCS controls stay in V1.1."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
import time
from unittest.mock import patch

from runtime import agent_launcher, hardware_gateway
from runtime.campaign_evaluator import benchmark
from runtime.phase16f import canonical_sha
from runtime.phase17 import read, sha
from tools.efficient.brief import build, fingerprints

CLIENT = Path(__file__).with_name("client.py")
PROMPT = """Independently diagnose and repair the RTL in bundle/input. Use only that public
input and the local ./aicflow interface. No external services, hidden tests,
other sessions, changing inputs, assertions, testbenches or simulation controls.
Minimize total cost while fixing the underlying logic. Aim for 3-6 shell calls
with <12k characters printed in total. Avoid directory dumps and broad file reads.
1. Run ./aicflow start first. It performs the REQUIRED original VCS replay
(PASS means reproduced) AND gives a citable brief. Wait for it. Do not rerun.
Read the first hypothesis if present, verify it against the spec and controls,
and reuse its exact E IDs. Hypotheses and event times are not proof of cause.
2. If needed use ./aicflow find 'regex' source/ [--limit 2500] for locations,
then ./aicflow lines PATH:START-END ... for citable numbered source. Group
targeted questions. Paths are relative to bundle/input. Avoid rereading evidence.
3. Prefer ONE shell call with set -e and TWO quoted heredocs. First feed
./aicflow patch a JSON array [{"path":"source/...","old":"unique exact substring","new":"replacement"}]
on stdin. This creates output/candidate.diff without changing the input.
Then feed ./aicflow finish --stdin the full diagnosis JSON. It writes diagnosis,
validates the patch on the public seed, and submits on PASS. Stop immediately
on PATCH_SUBMITTED. Never submit again. Only one validation is available.
Diagnosis JSON keys: schema_version (1), challenge_id, root_cause_class,
primary_module, primary_signal (strings), causal_facts, patch_invariants,
revalidation_stages (nonempty string arrays), diagnosis_details (object
with exactly first_failure_cycle (integer or "UNKNOWN", never guess),
failure_time ({"value":number,"unit":"ns"} or "UNKNOWN"), root_cause,
causal_propagation (string array), related_signals (string array),
evidence_ids (array of strings e.g. ["E1","E4"], cite actual log and relevant
RTL), proposed_fix, confidence (number 0..1)). Be concise and specific.
If no safe fix, submit an appropriate non-repair status.
The generic API below is fallback only. start and finish include the required
replay, validation and submission steps. Do not duplicate them.
"""


class Pending:
    """Start public analysis while the CLI boots and the original VCS job runs."""
    def __init__(self, packet, config, private, mode, expected, limit):
        self.expected = expected
        self.private = private
        self.analysis_breakdown = {"execution": "overlap", "duration_receipt": "performance.json"}
        self.provider_usage = self.provider_token_budget = self.last_validation = None
        self.started = time.monotonic()
        pool = ThreadPoolExecutor(max_workers=1)
        self.future = pool.submit(self.prepare, packet, config, mode, limit)
        pool.shutdown(wait=False)

    def prepare(self, packet, config, mode, limit):
        # Cold per arm. No preflight graph, rank, answer or packet cache.
        view = build(packet, config, self.private / "graph-cache", mode)
        view.debug.max_total_estimate = limit
        actual = fingerprints(view)
        timing = {**actual, "analysis_seconds": round(time.monotonic() - self.started, 4),
                  "breakdown": getattr(view.debug, "analysis_breakdown", {})}
        benchmark.write(self.private / "performance.json", timing)
        if any(value != self.expected[key] for key, value in actual.items()):
            raise ValueError("runtime analysis differs from the frozen probe")
        return view

    def query(self, query):
        view = self.future.result()
        view.debug.provider_usage = self.provider_usage
        view.debug.provider_token_budget = self.provider_token_budget
        view.debug.last_validation = self.last_validation
        result = view.query(query)
        if query["action"] == "brief" and canonical_sha(result) != self.expected["brief_sha256"]:
            raise ValueError("public delivery differs from the frozen probe")
        return result

    def materialize(self, diagnosis):
        return self.future.result().materialize(diagnosis)

    def verify(self):
        return self.future.result().debug.verify()

    @property
    def root(self):
        return self.future.result().debug.root


class Gateway(hardware_gateway.HardwareGateway):
    def __init__(self, packet, analysis_config, regression, workspace, private, telemetry, replay,
                 *, mode):
        self.mode = mode
        self.workspace, self.private = Path(workspace), Path(private)
        self.regression, self.telemetry, self.replay = regression, telemetry, replay
        self.exchange = self.workspace / "exchange"
        self.handled, self.receipts, self.submission = set(), [], None
        self.validated = None
        binding = read(self.private.parent / "delivery.json")
        if (binding["config"] != canonical_sha(analysis_config)
                or binding["packet"] != sha(Path(packet) / "challenge.json")
                or binding["client"] != sha(CLIENT)):
            raise ValueError("changed public inputs or interface")
        client = self.workspace / "aicflow"
        client.write_bytes(CLIENT.read_bytes())
        client.chmod(0o700)
        self.debug = Pending(packet, analysis_config, self.private, mode, binding[mode],
                             telemetry.budget.tokens)

    def public_validate(self, remaining):
        self.validated = None
        result = super().public_validate(remaining)
        if result["status"] == "PASS":
            receipt = self.private / f"public-validation-{len(self.receipts)}" / "receipt.json"
            self.validated = read(receipt)["patch_sha256"]
        return result

    def read_output(self, name, max_bytes):
        data = super().read_output(name, max_bytes)
        if (name == "candidate.diff" and getattr(self, "submitting", False)
                and hashlib.sha256(data).hexdigest() != self.validated):
            raise ValueError("submitted patch did not pass public validation")
        return data

    def submit(self, request):
        self.submitting = True
        try:
            return super().submit(request)
        finally:
            self.submitting = False


def main():
    # Only the campaign wrapper releases a one-use dispatch ticket.
    private = Path(sys.argv[sys.argv.index("--private")+1]).resolve()
    ticket = private.parent / (private.name + ".ticket")
    if read(ticket) != {"argv": canonical_sha(sys.argv[1:]), "launcher": sha(__file__)}:
        raise ValueError("unbound session")
    ticket.rename(ticket.with_suffix(".started"))
    with (patch.object(hardware_gateway, "HardwareGateway", Gateway),
          patch.object(agent_launcher, "prompt", lambda arm: PROMPT)):
        return agent_launcher.main()


if __name__ == "__main__":
    raise SystemExit(main())
