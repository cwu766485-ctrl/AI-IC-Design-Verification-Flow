# M4.1 branch integration audit

Audit date 2026-12-19. Local refs were inspected before creating the closure
branch. All three refs are direct ancestors of the selected base.

| Branch | Tip | Relation and contribution |
|---|---|---|
| feature/m4-agent-intelligence-validation | 81620d0 | Evidence-driven workflow (39d2178) and correction of workflow-call versus agent telemetry |
| feature/m4-blind-debug-benchmark | 0f0e9e5 | Descends from 81620d0 through 7f96058 and f43b811. Adds packager, exact structured scorer, testbench inputs and licensed known-candidate replay report |
| feature/m4-matrix-sensitivity-experiment | 8ee8db6 | Direct child of 0f0e9e5. Adds 1,163-line controlled Matrix sensitivity JSON plus M3 documentation updates |
| feature/m4-independent-blind-debug-closure | based on 8ee8db6 | Integrates all three via ancestry |

Commands used: `git log --graph --oneline --all`, `git branch -avv`,
`git worktree list`, `git diff --stat <ancestor>..<descendant>`. The
agent-to-blind delta comprises seven files (514 additions, 68 deletions).
The blind-to-sensitivity delta comprises three files (1,197 additions, 18
deletions). No branch merge or cherry-pick was needed. The original checkout
was clean on feature/v2-nm6008-synopsys-rtl-to-gds-spec at 2349d61; that ref
remains available.

## Implementation findings

- `blind_debug_benchmark.py` v1 copied ordered RTL, testbench, spec and log;
  it separated key files and hashed inputs. It scored exact structured
  fields but did not verify a diagnosis freeze, reproduce the failure,
  execute a fresh session or qualify a candidate. Malformed/missing list
  fields could incorrectly match empty expected lists or raise errors.
- `EvidenceWorkflowRunner` in `optimization_readiness.py` implements
  deterministic evidence extraction and a next-action policy. Its
  compatibility alias `AgentWorkflowRunner` has identical behavior.
  Simulator time and operation-local cycles are distinct. The capture
  workflow has no model invocation, diagnosis, patch generation or regression.
- The legacy challenge preparation report references a temporary packet and
  a known Candidate 001 correction. The report correctly disclaims blind
  accuracy. Its historical packet and log locations were unavailable in this
  host's current /tmp; newly reproduced tasks use retained source collateral.
- Matrix sensitivity evidence is an architectural parameter sweep, separate
  from a blinded diagnosis. The previously archived
  MATRIX_AGENT_DEBUG_DEMO_2026-11-14.json contains known fault input and is
  excluded from agent bundles. The sensitivity artifact and all prior
  reports remain in the branch history.
- M4.1 adds an evaluator-side runner for attached reproduction, hash-sealed
  input, explicit external handoff, frozen response, independent scoring,
  RTL-only candidate and regression gates. Existing packager CLI remains
  supported. Scoring rejects malformed list fields and invalid keys.

## Preservation and tests

The sibling RTL repositories were inspected with read-only Git commands.
Initial heads were NMAForge 9015e925, DSM fbcefa0 and NutShell aefb461.
NMAForge was clean. DSM had two modified documents and one untracked review.
NutShell had ten modified documents. The post-execution status of all three
matched that inventory. All simulations ran from standalone copies under
/var/tmp/aicflow-m41-private. Existing worktrees and historical patches
were preserved.

Baseline Python suite: 124 passed (14.92 s). M4.1 regression suite: 143
passed, including 19 new parameterized test cases. These are
Python orchestration/scoring tests and use synthetic commands in the
end-to-end handoff fixture.
