# M4.1 telemetry contract

One record per actual arm/task session. All unavailable values use
the explicit string UNKNOWN. Zero denotes measured zero. No known-answer
replay or deterministic evidence capture populates agent token counts
or agent tool-call metrics.

| Field | Type and source |
|---|---|
| model_identifier | Exact model identifier from launch/run metadata |
| reasoning_effort | Actual configured reasoning effort |
| input_tokens, output_tokens | Nonnegative integer counts from model provider |
| tool_calls | Nonnegative integer count of actual agent-initiated calls |
| simulation_count | Nonnegative integer count of agent-initiated simulator invocations |
| wall_clock_seconds | Nonnegative elapsed seconds from independent session start through response freeze |
| eda_runtime_seconds | Nonnegative EDA elapsed duration summed across actual agent-owned EDA commands |
| failure_classification | Observed symptom/class, independently adjudicated causal classification where applicable |
| diagnosis_accuracy | Frozen prediction score with per-criterion booleans and adjudication if used |
| patch_correctness | PASS only after independent patch origin, complete validation and semantic review |
| regression_outcome | PASS, FAIL, BLOCKED or NOT_RUN from evaluator gate results |
| evidence_completeness | PASS only with isolation record, model/budget, packet, frozen outputs, key/scoring hashes, complete command logs and integrity review |

Comparison identity fields are arm, challenge_id, session_id,
packet_sha256, budget, scoring_sha256 and regression_plan_sha256, plus
independent_execution. The comparison helper checks these identities
and the metric availability. Record measurement convention for total
tokens across turns, tool retries, compilation versus simulation and
parallel durations consistently across the arms.

Evaluator reproduction and verification have distinct counters
evaluation_simulation_count and evaluation_eda_runtime_seconds. Each stage
record includes kind, argv, actual exit code, seconds, status and
SHA-256 of combined stdout/stderr. This avoids crediting model efficiency
for evaluator activity. The packet manifest hashes each source/spec/log.
The private seal hashes the manifest and config. Diagnosis, patch,
attestation, key, score and validation receipts are preserved.

The capture runner's historical null telemetry fields reflect unavailable
measurements. New benchmark records normalize unavailable measurements to
UNKNOWN, preserving the legacy API contract. For this milestone's actual
independent trials all model-related measurements, diagnosis scores and
new patch correctness are UNKNOWN. See evaluation-results.md for measured
licensed reproduction data.
