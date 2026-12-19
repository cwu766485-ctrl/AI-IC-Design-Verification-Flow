# M4.1 pilot task inventory

Evaluator-only inventory. Do not supply this document, repository history,
the original debug campaign, or the answer directory to a trial agent.
The agent receives a neutral hashed packet and the session contract.

## Selected tasks

| Neutral ID | Project | Origin | Source and stimulus | Archived evidence |
|---|---|---|---|---|
| task01 | NMAForge | Historical defect reconstruction | Common source 23715fde2ec3d14c49d70be7b12c1e13c50bbdad; F4 before-fix RTL; ccl_kv_append_test seed 2 | F4_KV_Context manifest, before/after logs, fix c8338ac4 |
| task02 | NMAForge | Historical defect reconstruction | Same common source, F7 before-fix RTL; ccl_err_sweep_test seed 1 | F7_SFU_Deadlock manifest, before/after logs, fix ab25e730 |
| task03 | NMAForge | Historical defect reconstruction | Same common source, F9 before-fix RTL; ccl_fsm_close_test seed 2 | F9_Matrix_Early_Done manifest, before/after logs, fix e263507d |
| task04 | DSM TX | Historical defect | Parent c6eb99258821a1d06ba46fd4b8ca03d1ca9bc083 of 19d29536; directed TX CDC reset replay | 19d29536 source diff and coverage root-cause report, original product seed 610713 |
| task05 | DSM TX | Injected RTL mutation and checker qualification control | 19d29536 source revision, generic TX async FIFO with one payload corruption, four-word cross-clock test | Actual FIFO implementation and assertion contract inspected; newly generated mutation and paired clean control |
| task06 | NutShell Cache | Historical defect | Parent 91ff093289b8a2feab1d544bee11cfd9efe6e27d of 05b68d6; SV adaptation of racing full-set shared stores | 05b68d6 commit, new historical Toffee test and litmus evidence (600 iterations) |

The three NMA tasks come from separate reconstructed single-defect source
trees in NMAForge-debug-campaign. Their raw historical manifests record
individual before/after RTL hashes and 135 compared source files. The
new packet uses the dependency closure needed by the CCL UVM compile,
including the independent scoreboard, reference model and assertions.
The reconstructed base is distinct from the original historical commit
parents. Raw simulation logs were regenerated with FSDB and coverage
instrumentation omitted; assertions remain enabled. F7 reproduces the
same operation timeout but at a different simulator timestamp (53670035000
ps versus archived 50002905000 ps).

DSM task04 is a newly written block-level reproduction of the historical
product contract. Task05 is an injected mutation, separate from the
historical-defect accuracy population. The corresponding unmutated FIFO
is a clean control. It is not an additional blind task. The cache replay
uses the original SV bench drivers, reference models, monitors and
assertions with a new full-set sequence adapted from the historical
Python test. The original tool flow was Verilator/Picker/Toffee.
VCS required a default timescale and testbench-only `always_ff` to
`always` adaptations in the selected DV files because multiple procedural
drivers were rejected. No product RTL, assertion expression, scoreboard
expression or check was removed. The known fixed RTL passes the adapted
sequence. The source/testbench hashes reflect these adaptations.

## Local evaluator material

Root `/var/tmp/aicflow-m41-private` (mode 0700), outside all Git worktrees.
NMA tasks use `qualified-config.json`; DSM and Cache tasks use
`qualified-config-v2.json`. Each task retains preparation scripts,
source copies, stage logs, baseline JSON and packet seal. The packet
contains only ordered source dependencies, behavioral spec, commands,
raw failure log, seed and hashes. The private `answer-keys` sibling
directory holds six scoring keys, each mode 0600. The keys' SHA-256 values
are pinned in the evaluator configs. Key contents and known reference
patches remain evaluator-only.

| Task | Relative packet | Input count (excluding challenge.json) | Reproduction | Independent execution |
|---|---|---:|---|---|
| task01 | task01/closure/packet | 54 | PASS | BLOCKED |
| task02 | task02/closure/packet | 54 | PASS | BLOCKED |
| task03 | task03/closure/packet | 54 | PASS | BLOCKED |
| task04 | task04/closure/packet | 6 | PASS | BLOCKED |
| task05 | task05/closure-v2/packet | 4 | PASS | BLOCKED |
| task06 | task06/closure-v3/packet | 37 | PASS | BLOCKED |

The task-specific packet input hashes are in challenge.json. Full
manifest and log hashes appear in [evaluation-results.md](evaluation-results.md).
The file sets were reviewed against the source dependencies, source
comments, raw logs and task labels before handoff. The review is a
curator content review, not a proof that no model has seen public
historical material in its training corpus.

## Regression qualification

NMA task configs include the existing default and option-build CCL
regression matrix and three evaluator-private additional mixed seeds.
The intentional scoreboard self-check is a negative control and requires
a precise expected diagnostic plus the self-check completion marker.
The named direct replays use the relevant directed UVM test with an
additional seed. Candidate runs have not occurred; complete plan
qualification on a corrected reference is still pending.

DSM and NutShell now also have private, source-bound targeted and
three hidden seeded regression variants qualified on known-correct RTL.
DSM task04 varies legal reset-release timing; task05 varies payload and
write/read stalls over FIFO wraparound. Both compile and pass the existing
14:8 gearbox block test (8 source beats, 14 core words). Full TX product
UVM regression and XPM-specific hardware tests remain unqualified.
The cache hidden variant varies full-set store targets. Its original
coherence SV regression was copied as private collateral, adapted for
VCS with the same DV portability changes, and passed the smoke,
five actual Makefile seeds, L2 multisnoop case and Directory MSHR
bank test. Original Verilator coverage merging and Picker/Toffee
regression remain unrun. All these qualification runs used historical
reference RTL; no independent agent patch was tested.
Private fixture hashes are pinned in the v2 configs and fixtures are
copied only after candidate integrity checking.
