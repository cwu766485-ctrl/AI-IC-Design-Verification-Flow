# M4.1 benchmark methodology

## Four independent results

1. Reproduction is an evaluator run of the frozen faulty sources using the
   original seed and a prespecified failure signature. Compilation must
   succeed; a simulation with a failing checker or fatal diagnostic is
   expected. A failure from missing tools, a license error or timeout alone
   does not establish the intended RTL defect.
2. Diagnosis is the newly launched agent's structured causal hypothesis.
   Freeze diagnosis.json and candidate.diff before opening the private
   scoring key. Exact structured score is a strict reproducible metric;
   a semantically equivalent diagnosis may need a separate blinded
   human adjudication recorded against the same frozen response.
3. Candidate generation is the agent's own patch. Historical patches and
   evaluator controls never contribute to this metric.
4. Correctness is separate from diagnosis score. Apply the candidate in a
   clean evaluator copy; run all qualified validation gates. A final
   semantic review must confirm behavior and assertion integrity.

## Evaluator command surface

Use Python 3.11+ from the Flow checkout. The evaluator runs
`skills/rtl-ppa-optimization/scripts/independent_blind_debug.py`.
The JSON task config contains a private source root, relative file allowlist,
spec path, challenge ID, seed, prespecified failure signature, allowed RTL
paths, per-stage command vectors, timeout and required regex markers.
The first two stages must be compile and failed_seed. Remaining required
kinds are directed, hidden_random and mandatory; compile can recur for
different configurations. Optional private fixtures include path, source
and SHA-256, copied only after candidate integrity checking. The stage
commands are evaluator-controlled. Agent-supplied shell commands are
never used as scoring or regression commands.

```bash
python skills/rtl-ppa-optimization/scripts/independent_blind_debug.py prepare \
  /private/task-config.json /private/new-trial
```

Prepare builds and runs in a copy of the packet source. The packet
challenge.json pins all input bytes and reproduction argv; use source/
as the working directory. The evaluator seal additionally hashes
challenge.json and the private config. The packet is read-only on disk.
An external seal is necessary because a same-user process can change
permission bits. Failed preparation retains diagnostics and cannot
produce a handoff receipt.

## Isolation and two matched configurations

A uses a general-purpose agent with shell access and the packet. B gets
the identical packet plus the existing generic EDA and verification
skills and Stage Runtime, with the deterministic evidence collector.
The default B allowlist excludes M4 scorer, reference answers, examples,
historical docs, prior logs, project-specific adapters and Git history.
The generic runtime is a 16-file subset. Runtime files are hashed in
the handoff manifest. Invoke through Python from runtime/ (for example
`python aicflow`) and read the included SKILL.md files. Tool binaries and
required UVM/library support are supplied through the same externally
isolated execution environment in both arms.

Choose identical model identifier, reasoning effort and budget JSON
(e.g. token, tool-call, simulation and wall-time caps) before the sessions.
Both arms obtain identical engineering input, seed, command, scoring key,
hidden regression plan and evaluation rules. The B tools are the treatment.
Use new external agent sessions with no inherited conversation or memory,
no host filesystem access beyond the exported bundle, and no access to
this checkout, neighboring source worktrees, private evidence or the
other arm's transcript. A fresh container/VM or independently administered
sandbox is suitable only if the evaluator verifies mounts, tool access,
network/source restrictions and session provenance. A directory copy,
working-directory setting, read-only permission or same-user shell alone
does not provide that boundary.

```bash
python skills/rtl-ppa-optimization/scripts/independent_blind_debug.py handoff \
  /private/task-config.json /private/new-trial --arm A \
  --export /external/new-bundle-a --model MODEL_ID \
  --reasoning-effort high --budget-json /private/budget.json
```

Repeat with B and a different new export path. Transfer only the bundle
to the independent session. The command returns BLOCKED for independent
execution, because export is only a handoff. Review the final bundle's
files and hashes before transfer. Record trusted externally observed
session ID, arm, challenge ID, model, reasoning effort, budget,
handoff_sha256 (the evaluator receipt hash), isolation_review PASS and
available telemetry in an evaluator-authored attestation outside the
agent response directory. Keep the raw transcript externally private.
The two trials require distinct session IDs. The evaluator, not the
model, determines the isolation review result. A handoff rehearsal
does not authorize an independent run or demonstrate tool isolation.

```bash
python skills/rtl-ppa-optimization/scripts/independent_blind_debug.py freeze \
  /private/task-config.json /private/new-trial --arm A \
  --response /external/returned-response \
  --attestation /private/session-attestation.json
python skills/rtl-ppa-optimization/scripts/independent_blind_debug.py score \
  /private/task-config.json /private/new-trial --arm A --key /private/key.json
python skills/rtl-ppa-optimization/scripts/independent_blind_debug.py validate \
  /private/task-config.json /private/new-trial --arm A
```

The diagnosis uses schema_version 1, challenge_id, root_cause_class,
primary_module, primary_signal, causal_facts, patch_invariants and
revalidation_stages. Key hash is pinned before handoff. Keys and score
outputs are never included in an agent export. Score records key and
frozen prediction hashes. Files and receipt are sealed. Exact field
scoring has a strict list type check; empty expected lists still require
explicit lists in the prediction. No claim of accuracy is made from a
key, a mock prediction or a historical patch.

## Validation contract

- Candidate patch must be nonempty, apply cleanly to the frozen snapshot,
  change only allowlisted RTL and preserve the complete original file
  set. Compiler arguments, specification, scoreboard, testbench and
  scoring logic remain evaluator-controlled.
- Preserve inline assertions, assume/cover/bind/property declarations,
  diagnostic/termination tasks and relevant compiler/synthesis directives.
  The static protected-line check is conservative and cannot establish
  semantic integrity (e.g. changing a signal that feeds an assertion).
  An independent RTL/spec/checker review is required before awarding
  patch correctness. Test bypass, hardcoded outputs and specification
  weakening are grounds for rejection.
- Every stage requires exit code zero, configured completion markers,
  no unintended fatal/error diagnostics, and, for UVM, exactly one
  zero-error and zero-fatal summary. An explicitly specified negative
  control must match its exact diagnostic count and completion marker.
  Missing logs, missing markers and incomplete mandatory plans fail closed.
- Check source hashes after every command. Timeouts and tool unavailability
  cannot produce a PASS. Stage runtimes and log hashes are retained.
  The stage runner requires trusted command vectors and does not sandbox
  adversarial RTL or simulator plug-ins; evaluator tool execution should
  also be isolated for untrusted submissions.
- Run the failing seed, distinct targeted test, hidden seeded randomized
  tests and existing mandatory regression (including alternate builds where
  required). Report simulator/coverage limitations and semantic review
  separately. No independent repair is awarded before all gates pass.

## Comparison

Compare matched pairs only, with both isolation reviews, actual model and
budget, identical packet/scoring/plan hashes, complete telemetry and distinct
session identifiers. Report per-task diagnosis accuracy, validated repair,
regression outcome and resource deltas. Keep historical defects and injected
mutations distinct in aggregate results. The comparison helper returns
NOT_COMPARABLE when these prerequisites or numeric measurements are absent.
