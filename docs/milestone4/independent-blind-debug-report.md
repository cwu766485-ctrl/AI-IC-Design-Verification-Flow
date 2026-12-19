# M4.1 Independent Blind RTL Debugging and Reproducible Evaluation Closure

**Milestone status: BLOCKED.** Framework implementation, source-bound
failure reproduction, mock verification and pilot preparation advanced.
Six distinct licensed failures are reproducible across the three IPs.
Actual independent agent evaluation has not occurred. The first genuinely
independent benchmark therefore remains open.

Development branch: `feature/m4-independent-blind-debug-closure`,
based on `8ee8db6`, which contains all three earlier M4 branches.
Original NMAForge, DSM and NutShell worktrees were preserved.

## Acceptance matrix

| Requested item | Status | Evidence |
|---|---|---|
| Compare three branches and integrate on new branch | PASS | Linear ancestry audited; latest base selected |
| Separate failure reproduction, diagnosis, patch and validation | PASS | New evaluator harness and methodology |
| Isolated, hash-sealed failing snapshot and private keys | PASS | Six curated packets and private keys; all baseline failures reproduced |
| Executable independent session handoff | PASS | A/B bundle export and freeze contract, exercised in rehearsal |
| Actual external isolation and fresh model execution | BLOCKED | No independent session or trusted external run metadata |
| Freeze real diagnosis before scoring | NOT_RUN | Mock test PASS; no independent response |
| Independent candidate patch generation | NOT_RUN | No independent response |
| Compile and original failing seed on independent candidate | NOT_RUN | Six faulty source runs and three known-reference controls executed separately |
| Directed, hidden random and mandatory candidate regressions | NOT_RUN | Generic gates implemented; DSM/Cache block-level functional plans qualified on known controls; full product qualification BLOCKED |
| Assertion/checker integrity | PASS (framework/mock) | File-set, protected RTL-line, hash and diagnostic gates tested |
| Semantic candidate integrity and functional correctness | NOT_RUN | Requires real independent patch and evaluator review |
| Telemetry contract and evaluator stage counts | PASS | UNKNOWN used for absent actual model measurements |
| Three NMA, two DSM TX, one NutShell task | PASS | Five reconstructed/historical defects and one injected mutation |
| Baseline A/B export shape and identical input | PASS | Identical packet inventories, B generic runtime subset |
| Actual matched comparison | NOT_COMPARABLE | No independent model results |
| Seven requested M4.1 reports | PASS | Links below |
| Automated isolation, leakage, scorer, false-success and integrity checks | PASS | 143 Python tests passed |
| M5 implementation | NOT_RUN | Held pending documented M4.1 closure |

## Engineering result

Licensed VCS ran six failing snapshots on their specified seeds, all
with exit code zero. Error/fatal diagnostics and required result markers
are thus mandatory. New control executions on historical fixed DSM,
clean injected-mutation control, and historical fixed NutShell RTL
each passed their corresponding replay and additional private targeted,
randomized and existing block/cache functional tests. The NMA historical archives
also retain corrected after-run evidence. The six input packets are
sealed independently of those controls.

The new evaluator harness fails closed on mismatched packet hashes,
invalid response identities, unqualified stage plans, non-RTL changes,
checker directive modifications, missing pass markers and unintended
diagnostics. Semantic patch review and verified external isolation
remain necessary before an independent repair can pass. No agent
accuracy, repair rate, token efficiency or AICFlow superiority is claimed.

The diagrams supplied with the milestone inform the distinction between
evidence acquisition, causal inference, candidate generation and
verification. Architecture search and M5 expansion remain deferred.

## Deliverables

- [Branch integration audit](branch-integration-audit.md)
- [Benchmark methodology](benchmark-methodology.md)
- [Pilot task inventory](pilot-task-inventory.md)
- [Telemetry contract](telemetry-contract.md)
- [Evaluation results](evaluation-results.md)
- [Remaining blockers](remaining-blockers.md)

Evaluator-only evidence and retained preparation scripts are at
`/var/tmp/aicflow-m41-private` on this host. The code and reports live
in the Flow development branch. Original RTL, raw VCS logs,
private specifications and answer keys are outside the Git repository.
