"""Trusted request gateway for bounded public evidence and repair submission."""
import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from runtime.hardware_debug import HardwareDebug, STATUSES, EvidenceBudgetExceeded
from runtime.evidence.context_budget import cost
from runtime.campaign_evaluator import UNSAFE_ADDITION, benchmark


class HardwareGateway:
    def __init__(self, packet, analysis_config, regression, workspace, private, telemetry, replay,
                 *, mode="hardware"):
        from runtime.basic_debug import BasicDebug, PublicInputs
        self.mode = mode
        if mode == "manual":
            self.debug = PublicInputs(packet)
        elif mode == "basic":
            self.debug = BasicDebug(packet, analysis_config)
        elif mode == "hardware":
            self.debug = HardwareDebug(packet, analysis_config)
        else:
            raise ValueError("unknown evidence mode")
        if mode != "manual":
            self.debug.max_total_estimate = telemetry.budget.tokens
        self.regression, self.workspace, self.private = regression, Path(workspace), Path(private)
        self.telemetry, self.replay = telemetry, replay
        self.exchange = self.workspace / "exchange"
        self.handled = set()
        self.receipts = []
        self.submission = None

    def read_output(self, name, max_bytes):
        path = self.workspace / "output" / name
        # O_NOFOLLOW prevents model-controlled symlink reads by the evaluator.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("artifact must be regular file")
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("artifact exceeds size limit")
        return data

    def screen_patch(self, patch, run):
        self.debug.verify()
        if not patch.strip() or any(UNSAFE_ADDITION.search(line[1:]) for line in patch.decode().splitlines()
                                  if line.startswith("+") and not line.startswith("+++")):
            raise ValueError("invalid patch or simulation control/external access")
        run.mkdir(mode=0o700)
        source = run / "source"
        benchmark.copy_snapshot(self.debug.root / "source", source, self.regression["files"])
        patch_path = run / "candidate.diff"
        patch_path.write_bytes(patch)
        subprocess.run(["git", "apply", "--", str(patch_path)], cwd=source, check=True, capture_output=True)
        benchmark.integrity(self.debug.root / "source", source, self.regression["patchable_rtl"])
        return source, patch_path

    def public_validate(self, remaining):
        if self.telemetry.simulations >= self.telemetry.budget.simulations or remaining <= 1:
            return {"status": "BUDGET_EXCEEDED"}
        patch = self.read_output("candidate.diff", 500000)
        run = self.private / f"public-validation-{len(self.receipts)}"
        source, patch_path = self.screen_patch(patch, run)
        import time
        start = time.monotonic()
        stages = []
        for original in self.regression["stages"][:2]:
            stage = dict(original)
            stage["timeout"] = max(1, min(stage.get("timeout", 300), int(remaining - (time.monotonic() - start))))
            if stage["kind"] == "failed_seed":
                self.telemetry.simulations += 1
            # Same clean environment as public original replay.
            env = {key: os.environ[key] for key in ("VCS_HOME", "SNPSLMD_LICENSE_FILE", "LM_LICENSE_FILE", "VCS_ARCH_OVERRIDE") if key in os.environ}
            env.update(PATH="/usr/local/bin:/usr/bin:/bin", HOME=str(run), LANG="C.UTF-8", TMPDIR=str(run))
            result = benchmark.execute(source, stage, run / (stage["name"] + ".log"), env=env)
            self.telemetry.eda_seconds += result["seconds"]
            stages.append(result)
            if result["status"] != "PASS":
                break
        report = {"status": "PASS" if len(stages) == 2 and all(s["status"] == "PASS" for s in stages) else "FAIL",
                  "scope": "public_original_seed", "stages": [{"name": s["name"], "status": s["status"]} for s in stages]}
        if report["status"] == "FAIL":
            tail = (run / (stages[-1]["name"] + ".log")).read_text(errors="replace").splitlines()[-8:]
            report["public_feedback"] = "\n".join(tail)[-1500:].replace(str(run), "<public-validation>")
        benchmark.write(run / "receipt.json", {"result": report, "stages": stages, "patch_sha256": benchmark.sha(patch_path)})
        return report

    def submit(self, request):
        status = request["status"]
        if status not in STATUSES or self.submission is not None:
            raise ValueError("invalid or repeated terminal submission")
        if status == "PATCH_SUBMITTED":
            diagnosis = json.loads(self.read_output("diagnosis.json", 100000))
            normalized = self.debug.materialize(diagnosis)
            patch = self.read_output("candidate.diff", 500000)
            self.screen_patch(patch, self.private / f"submission-screen-{len(self.receipts)}")
            # Freeze trusted copies, not model-mutable artifacts.
            target = self.private / "hardware-submitted"
            target.mkdir(mode=0o700)
            benchmark.write(target / "diagnosis.json", normalized)
            (target / "candidate.diff").write_bytes(patch)
            (target / "diagnosis-with-ids.json").write_text(json.dumps(diagnosis))
        self.submission = status
        return {"status": status}

    def poll(self, remaining):
        self.replay.poll(remaining)
        for path in sorted(self.exchange.glob("evidence-request-*")):
            if path.name in self.handled or not re.fullmatch(r"evidence-request-[a-f0-9]{32}", path.name):
                continue
            self.handled.add(path.name)
            identifier = path.name.removeprefix("evidence-request-")
            if len(self.handled) > self.telemetry.budget.tool_calls:
                self.telemetry.violation = "TOOL_BUDGET"
                return
            request = None
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError("invalid request type")
                    request = json.loads(stream.read(16384))
                if self.submission is not None:
                    raise ValueError("session already submitted")
                action = request["action"]
                if action == "validate":
                    response = self.public_validate(remaining)
                    if self.mode != "manual":
                        self.debug.last_validation = {"status":response["status"],"scope":"public_original_seed"}
                elif self.mode == "manual":
                    raise ValueError("manual arm provides public validation only")
                elif action == "submit":
                    response = self.submit(request)
                else:
                    response = self.debug.query(request)
                    if action == "state":
                        response["provider_usage"] = {key:getattr(self.telemetry,key) for key in
                            ("input_tokens","cached_input_tokens","output_tokens")}
                        response["provider_token_budget"] = self.telemetry.budget.tokens
                        response["budget_enforcement"] = "post_turn"
            except EvidenceBudgetExceeded:
                response = {"status": "BUDGET_EXCEEDED"}
            except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
                # Private paths and simulator command details stay in the evaluator.
                response = {"status": "TOOL_FAILURE", "error_type": type(exc).__name__}
            payload = json.dumps(response, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            self.receipts.append({"id": identifier, "request": request,
                                  "reply_cost_estimate": cost(response),
                                  "reply_sha256": hashlib.sha256(payload.encode()).hexdigest(),
                                  "status": response.get("status", "PASS")})
            responses = self.private / "evidence-responses"
            responses.mkdir(mode=0o700, exist_ok=True)
            with (responses / (identifier + ".json")).open("x") as stream:
                stream.write(payload)
            temp = self.exchange / ("reply-pending-" + identifier)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as stream:
                stream.write(payload)
            os.replace(temp, self.exchange / ("evidence-reply-" + identifier))
            return

    @property
    def records(self):
        return self.replay.records
