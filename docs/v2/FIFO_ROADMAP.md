# AICFlow V2.5–V2.9 FIFO extension

V2.5 elaborates and simulates a public FIFO contract. V2.6 gates and freezes candidates using public evidence and provides a separate simulation entrypoint for an independent caller. V2.7 measures two public planners on one synthetic development cohort. V2.8 and V2.9 have open study and release gates.

## V2.5 · Contract and public verdicts

The supported RTL profile is a single flat module with a zero-based unpacked storage array, simple named unsigned four-state ports, and one or more rising-edge `always` or `always_ff` processes. Each clocked process has a leading `if (reset) … else …` on the same mapped synchronous active-high reset. Depth is 2–256 and word width is 1–64. Combinational equations can use continuous assignments and net initializers. Memories hidden behind hierarchy, extra ports, alternate clocks, asynchronous reset, procedural loops, and registered read data are outside this profile.

The contract fixes the width, depth, port roles, storage name, flag and data timing, and simultaneous-operation policies. The pyslang adapter checks the elaborated directions, types, mapped clock and reset symbols, and storage shape. Optional `wr_ptr`, `rd_ptr` and `occupancy` signal names bind explicitly. An absent role is reported as undeclared. In that case wrap and capacity are checked through public FIFO behavior. A bound pointer has width `ceil(log2(depth))`, starts at zero and advances modulo the depth for every corresponding accepted operation, including bypass. A bound occupancy has width `ceil(log2(depth + 1))`.

The following behavior is sampled immediately before the active edge. An asserted reset clears pending data and takes priority at that edge. Before the reset edge, the flags still describe the pending occupancy. The first sample serves only to apply reset and later samples check initialization. Flags reflect occupancy before the active edge. Output data shows the oldest word whenever the FIFO contains data. Empty output is compared during an accepted bypass.

| Occupancy and request | Required behavior |
| --- | --- |
| Full, push and pop, `replace` | Return the old head and append the new word. |
| Full, push and pop, `pop-only` | Return the old head and reject the new word. |
| Empty, push and pop, `bypass` | Return the incoming word and leave zero pending words. |
| Empty, push and pop, `leave-one` | Retain the incoming word for a subsequent pop. |
| Full, push only | Reject the push. |
| Empty, pop only | Reject the pop. |

The independent Python queue creates the expected data and state. The generated bench emits numbered pre-edge samples. Reports distinguish elaboration, simulator compile, simulator execution, semantic simulation and required-obligation coverage. A coverage witness requires matching samples at its scheduled cycles. All 12 empty/middle/full crossed with no request/push/pop/both bins are directed. Explicit sequences verify boundary priority, payload order, wrap and reset while pending. A non-power-of-two depth has a separate wrap obligation. These are functional obligations over the planned sequences.

The output directory contains the original RTL bytes, canonical contract, plan with cycle expectations, generated bench, raw simulator logs, structured observations and `report.json`. The report links them by the contract, RTL, plan, bench and observation hashes. Review a simulator compile verdict independently of the elaboration verdict. A missing executable or license is recorded as unavailable.

## V2.6 · Public repair and independent evaluation

`runtime.fifo_public repair` checks the seed before asking for a candidate. Its public-text adapter receives only the contract, current RTL, public hashes, diagnostics, bounded observed mismatches, sampled FIFO/reset findings, and remaining reported token budget. It retries against the same public contract. The repair API accepts an injectable model callable for deterministic tests and defaults to the existing tool-free public Codex adapter. The model feedback path has no evaluator input. Unavailable tools and tool limits terminate the run with a status.

The limits are three model calls at most, two by default, with at most one more public check than model calls. Each call has a 180-second timeout, prompts are capped at 65,536 bytes, and RTL at 32,768 bytes. The default and maximum total reported input plus output token budget is 24,000. The public adapter reports usage after the call. Overshoot is charged and the resulting candidate is excluded before simulation. Consequently the token threshold bounds candidate admission and continued calls. It cannot guarantee a provider-side spend ceiling. Each simulator compile or execution has a 60-second timeout and a 2 MB log ceiling, polled at 100 ms intervals. The in-process frontend uses the RTL size limit and pyslang's own elaboration limits. WSL tool runs monitor `/mnt/f` at the repository's 20 GB threshold. The simulator runner also checks the output volume.

Only a candidate with passing elaboration, compile, semantic simulation and coverage is written to `frozen.json`. The freeze digest binds the contract, RTL and public-pass evidence. `runtime.fifo_score` verifies it and runs a caller-owned self-checking bench in a new directory. The bench top is `aic_fifo_eval_tb` and successful evaluation requires a zero exit and exactly one `AIC_FIFO_EVAL_PASS` line. The caller controls access to its bench and evaluation output. The independent entrypoint does not call repair. The fixture in this repository is a public smoke test of the handoff and is separate from the generated plan.

## Reproduction and measured results

Use Python with `requirements-test.txt` installed or on `PYTHONPATH`, and put `iverilog` and `vvp` on `PATH`. The measured environment used pyslang 12.2.0, Icarus 12.0 and VCS V-2023.12-SP1. The following commands use the existing F: guard on WSL. On Linux hosts without F:, execute the Python command directly. All commands that create outputs use fresh temporary directories and disable bytecode and pytest caching.

```bash
export PYTHONDONTWRITEBYTECODE=1
AIC_FIFO_RUN="$(mktemp -d /tmp/aicflow-fifo-accept.XXXXXX)"
export TMPDIR="$AIC_FIFO_RUN"
AIC_FIFO_EXAMPLE=examples/fifo_public

./aicflow guard -- python -B -m pytest -p no:cacheprovider --basetemp "$AIC_FIFO_RUN/targeted-tests" -q tests/test_fifo_public.py tests/test_v24_hardware_checkers.py
./aicflow guard -- python -B -m pytest -p no:cacheprovider --basetemp "$AIC_FIFO_RUN/all-tests" -q tests

./aicflow guard -- python -B -m runtime.fifo_public plan --contract "$AIC_FIFO_EXAMPLE/contract.json" > "$AIC_FIFO_RUN/plan.stdout"
./aicflow guard -- python -B -m runtime.fifo_public check --contract "$AIC_FIFO_EXAMPLE/contract.json" --rtl "$AIC_FIFO_EXAMPLE/fifo.sv" --output "$AIC_FIFO_RUN/icarus"
./aicflow guard -- python -B -m runtime.fifo_public check --contract "$AIC_FIFO_EXAMPLE/contract.json" --rtl "$AIC_FIFO_EXAMPLE/fifo.sv" --tool vcs --output "$AIC_FIFO_RUN/vcs"
./aicflow guard -- python -B -m runtime.fifo_public repair --contract "$AIC_FIFO_EXAMPLE/contract.json" --rtl "$AIC_FIFO_EXAMPLE/fifo.sv" --model-calls 0 --output "$AIC_FIFO_RUN/frozen"
./aicflow guard -- python -B -m runtime.fifo_score --frozen "$AIC_FIFO_RUN/frozen/frozen.json" --bench tests/fixtures/fifo_independent.sv --output "$AIC_FIFO_RUN/evaluated"
./aicflow guard -- python -B -m tools.fifo_cost --output "$AIC_FIFO_RUN/cost"
```

The final repository regression passed 547 tests, including 29 FIFO tests. In the executor sandbox, VCS could not reach its license server. The parent-run acceptance environment compiled and executed the public reference and the unchanged frozen repair with both Icarus and VCS. All four public checks matched all 18 obligations over 46 cycles. The live Sol repair used one call, with 13,799 input and 336 output tokens. The frozen candidate also passed the separate independent bench on both simulators. See the [development acceptance record](V25_V29_FIFO_ROADMAP.md) for the model, coverage, and score receipts.

### V2.7 · Paired planner cost on a predeclared synthetic cohort

The `synthetic-fifo-depth3-v1` cohort, declared in `tools/fifo_cost.py`, contains the reference and five fixed RTL changes for payload order, full priority, empty priority, pointer wrap, and reset with pending data. Both arms use the same contract, RTL case, queue oracle, simulator, and required obligation IDs. The isolated arm resets before each cross bin. The compact arm reuses state between bins. The script checks that both arms pass the reference and catch each control by observation after a successful compile and run.

| Arm | Required obligations per case | Controls caught | Model input/output tokens | Compiler launches | Simulator launches | Sampled cycles |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Isolated | 18 | 5/5 | 0 / 0 | 6 | 6 | 402 |
| Compact | 18 | 5/5 | 0 / 0 | 6 | 6 | 276 |

The compact plan used 126 fewer sampled cycles, a 31.3% reduction on this cohort. Launch counts were equal, and both arms used zero model calls. The measured saving applies to this public synthetic study.

### V2.8 · Prospective study gates

1. Before running either arm, register exactly 10 eligible development examples and 30–50 eligible evaluation examples. Record project and revision, provenance, eligibility, public contract and RTL hashes, required obligations, diagnosis or repair task, verifier version, and split membership. Keep projects and forks of the same design together. No evaluation project may appear in development. Give the executor only each example's public inputs.
2. Use the development examples to check reproducibility and choose the fixed comparison arms and budgets. Record predeclared eligibility, seed, tools, model versions and settings, retry and stop policy, and quantitative pass thresholds for the paired comparison. Freeze this protocol before giving the executor any evaluation example.
3. Register an independent evaluator and scoring rubric before evaluation. Score the frozen candidate once using the caller-owned verifier. No evaluator path, observations, or results go back into executor inputs. Record missing artifacts, budget exhaustion, tool failures, public admissions, independent catches or passes, model input/output tokens, launches, and observed cycles per example. Retain the registered denominators and report paired outcomes including attrition.
4. Open the reporting gate only when all preregistered cases are accounted for, independent receipts match freeze hashes, and scoring and aggregation replay. A protocol revision requires a fresh predeclared project-disjoint evaluation cohort. This extension has no registered V2.8 cohorts or blind metrics.

### V2.9 · Evidence inventory and release gates

The [development evidence manifest](results/fifo-roadmap/manifest.json) pins the published receipts. The archived independent bench was used only after the candidate was frozen and remains a development artifact. Neither the working public toolchain nor the independent bench results establish blind transfer. V2.8 and the research-release gate remain open.
