# M4.1 evaluation results

Recorded 2026-12-19 on local Linux with licensed VCS
V-2023.12-SP1_Full64. All sources were compiled and simulated in standalone
copies. Raw logs and evaluator manifests remain under
/var/tmp/aicflow-m41-private.

## Licensed failure reproduction

A PASS here means that the intended failure was observed with the sealed
sources and specified seed. All six compiles and all six simulation
processes returned exit code 0; every simulation log contained a
prespecified failure signature. This is direct evidence that process
exit status alone would falsely classify the runs.

| Task | Compile wall s | Sim wall s | Observed failure | Reproduction |
|---|---:|---:|---|---|
| task01 | 12.816 | 1.521 | CCL_MISMATCH; UVM errors 92, fatals 0 | PASS |
| task02 | 12.772 | 110.139 | CCL_DRV operation 0x38 did not finish; UVM fatal 1 | PASS |
| task03 | 12.817 | 0.969 | CCL_EARLY_DONE; UVM errors 2, fatals 0 | PASS |
| task04 | 1.626 | 0.268 | Fatal: input accepted before local startup | PASS |
| task05 | 1.370 | 0.266 | Fatal: FIFO data mismatch, index 0 | PASS |
| task06 | 2.575 | 0.317 | Fatal: dual-core response pair timed out | PASS |

Totals for the six qualifying reproductions are 6 compile invocations,
6 simulation invocations and 157.456 aggregate EDA command seconds.
Wall duration for the entire campaign is UNKNOWN; parallel EDA calls
make their summed runtimes unsuitable as a wall-clock estimate.
Three initial compile attempts failed during new DV adaptation (one DSM
port mismatch and two NutShell VCS compatibility issues). They are
retained in the original closure directories. Total failed compile
attempt runtime was 3.109 seconds.

## Known-reference controls

| Task | Evidence | Compile s | Sim s | Control |
|---|---|---:|---:|---|
| task01 | Archived corrected F4 UVM log, 100 checked | UNKNOWN | UNKNOWN | PASS (historical) |
| task02 | Archived corrected F7 UVM log | UNKNOWN | UNKNOWN | PASS (historical) |
| task03 | Archived corrected F9 UVM log | UNKNOWN | UNKNOWN | PASS (historical) |
| task04 | Newly compiled historical fixed RTL, same new TB | 1.628 | 0.216 | PASS |
| task05 | Newly compiled clean FIFO, same mutant-detecting TB | 1.577 | 0.266 | PASS |
| task06 | Newly compiled historical fixed RTL, same adapted TB | 2.776 | 0.267 | PASS |

New control EDA runtime totals 6.730 s (3 compiles, 3 simulations).
The known-reference controls provide test discrimination evidence.
They have no independent diagnosis or patch origin. No new coverage,
formal or PPA signoff was performed.

The reproduction/control subset including compile setup failures used
12 compiles and 9 simulations, with 167.295 aggregate EDA command seconds.
Per-command output, exit code, runtime and hashes are in evaluator JSON.

## Private regression-plan qualification

After the original replays, additional tests ran on the known controls,
with protected private fixtures and frozen source packets unchanged.

| Task | Targeted and hidden variants | Existing functional tests | Qualification |
|---|---|---|---|
| task04 | 1 targeted, 3 seeded legal reset-release variations | Generic 14:8 gearbox block | PASS |
| task05 | 1 targeted, 3 seeded payload/backpressure/wraparound variations | Generic 14:8 gearbox block | PASS |
| task06 | 1 targeted, 3 seeded full-set store variants | Main Top smoke, 5 prescribed seeds, isolated multisnoop, Directory MSHR bank | PASS |

The initial cache mandatory qualification used the wrong seed plusarg;
those five default-seed runs are retained and carry no unique-seed
credit. Corrected runs used the historical Makefile's +seed hexadecimal
values. The multisnoop marker and missing MSHR bank include closure were
also corrected in separate qualification attempts. All final listed
checks passed. Full DSM TX product UVM, original NutShell Verilator
coverage and Picker/Toffee remain unrun. This is functional qualification
of private plans with known reference RTL, separate from independent repair.

Qualification added 8 compile attempts and 28 simulator invocations
(including repeated/default-seed attempts), plus one missing-binary
attempt. Their aggregate stage duration was 76.786 seconds. Overall
local evaluator activity was 20 compile attempts, 37 simulator
invocations and 244.081 aggregate stage seconds including setup errors
and the missing-binary attempt. The qualification logs/JSON remain in
each private task directory under qualification-*.


## Hash anchors

These SHA-256 anchors are hashes of the complete challenge manifest
(which itself hashes every input file) and the raw failure log.
They can be checked against the sealed packet before export.

| ID | challenge.json | failure.log |
|---|---|---|
| task01 | c9f51892bcc4c5758804bf347d2921967da2e82a6f5d5b6b95e60f5248ca11a8 | 7aab0940a22a5e96194ce1a5c3e37e0e21377d2358bd91298dc4eb084845f669 |
| task02 | a32a330a550187a186eb51329b432e9227166504c8f0e1d4c167e2f95fe152eb | 9d8d93266557ec2bcc42dc5cf39731b0447c5c5646d40827196af0474541716e |
| task03 | b0df31052af5d4b5c72647f0bb056b657e8307c295fe69266d87fd79cba46ef0 | 823a89bb182b2b523b7a99a05803683619f9e4415cb1ad2f9499cae16c189f53 |
| task04 | 403caca975db20a3448351b1e0ab9d0d7afa9bb266f7eb65689a4a4f41bc7a19 | 455e0e567cb605a2a268c24edaa96d581d192d24b884c349569fdd2c40e1d851 |
| task05 | f2820079dda41a789946d50f13436024f53ed17907f62b778354193963aa47e8 | df6c913f23d0798e0181cc49e5f7b8df44988f32ad6ca798eb5fbee72407fdb7 |
| task06 | 2cb695c1e7f1782b72c294cebf7a1cadcadb515fdd3ae3ee92b331b18e60a027 | 4b46787b1043ef47178949050d028eb12f61cc333dd03b644017779b24882ea3 |

## Framework and mock tests

| Check | Result |
|---|---|
| Existing Python suite before changes | PASS, 124 tests |
| Full Python suite after implementation | PASS, 143 tests |
| Challenge copy allowlist, path escape/symlinks, answer path/content exclusion, file/hash integrity | PASS (mock tests) |
| Missing/malformed structured scorer fields | PASS (mock tests) |
| Exit-zero UVM errors/fatals, simulator fatal, assertion failure, incomplete results | PASS (mock tests plus six real reproductions) |
| Frozen mock response, exact scoring and candidate regression orchestration | PASS (mock test) |
| Modified checker and inline assertion rejection | PASS (mock tests) |
| Real evidence collector replay on task01 | PASS, EVIDENCE_COLLECTED, 103 parsed events, 0.007111 s capture |
| Export rehearsal A and B | PASS, packet inventories identical, B 16 runtime files, no model launched |

A/B rehearsal bundles are under /var/tmp/aicflow-m41-handoff; neither was
delivered to a model. Receipts are named A-handoff-rehearsal.json and
B-handoff-rehearsal.json in the task01 private evaluator directory.
These receipts are excluded from actual session provenance.

## Actual independent evaluation

| Task | Arm A diagnosis | Arm B diagnosis | Independent patch | Regression | Comparison |
|---|---|---|---|---|---|
| task01 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |
| task02 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |
| task03 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |
| task04 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |
| task05 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |
| task06 | BLOCKED | BLOCKED | NOT_RUN | NOT_RUN | NOT_COMPARABLE |

For every actual independent arm/task trial: model identifier, reasoning
effort, input tokens, output tokens, tool calls, simulation count, wall
clock time, EDA runtime, independent failure classification, diagnosis
accuracy, patch correctness and evidence completeness are UNKNOWN.
Regression outcome is NOT_RUN. The completed capture workflow and
evaluator VCS runs contributed zero independent evaluations.
No accuracy percentage, repair success percentage or efficiency
superiority can be inferred.
