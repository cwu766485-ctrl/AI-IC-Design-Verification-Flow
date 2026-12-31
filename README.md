# AI IC Design Verification Flow

Five Codex skills cover AI-native chip repositories, reproducible Synopsys EDA, verification closure, repository instructions, and RTL/PPA optimization.

## AICFlow V1.9 · 参数化与语句块修复 · 2026-12-31

[中文研究报告](docs/v1.9/REPORT_CN.md) · [逐题结果](docs/v1.9/offline/cases.csv) · [使用与复核](docs/v1.9/REPRODUCE.md)

可选离线入口 `python -B -m tools.v19 --help`。七个首次评价的开源历史缺陷中，V1.8 通过 0 个，V1.9 通过 1 个，唯一增益来自参数边界修复。未达到预登记跨项目门槛。旧开发集由 0/3 升到 3/3，原名与匿名成对合成回归维持 7/12。未运行真实模型对照，默认流程不变。

## AICFlow V1.8 · 结构化修复候选与独立验证 · 2026-12-31

[中文研究报告](docs/v1.8/REPORT_CN.md) · [逐项结果](docs/v1.8/offline/cases.csv) · [使用与复核](docs/v1.8/REPRODUCE.md)

新增可选命令 `python -B aicflow structured-repair --help`。固定每份输入最多 24 次外部补丁尝试，另计本地估算。V1.7 旧开发题的完整参考修改覆盖从 5/16 增至 13/16。新合成跨文件双处故障通过数从 1/6 增至 3/6，单处仍为 4/6。三个新开源历史缺陷全部未通过，保留参数变化导致的失败。未启动真实会话，默认流程不变。

## AICFlow V1.7 · 跨文件联合修复与项目隔离 · 2026-12-31

[中文研究报告](docs/v1.7/REPORT_CN.md) · [三组对照](docs/v1.7/trial/REPORT_CN.md) · [九次会话](docs/v1.7/trial/sessions.csv) · [使用与复核](docs/v1.7/REPRODUCE.md)

新增可选命令 `python -B aicflow complex-repair --help`。独立合成集的 16 个跨文件双处故障中，24 次尝试的联合搜索通过 1 个，三个对照均为 0 个。原名、匿名结果一致，收益集中在一个族。三个新开源项目上，原生、V1.6.1、V1.7 均修复 3/3。V1.7 相对原生总耗时少 26.63%，工具调用从 17 次降到 12 次，总 Token 少 0.79%，未缓存输入增加 1.75%。跨项目修复率提升未获证实，默认流程不变。

## AICFlow V1.6.1 · 修复提交与迁移复核 · 2026-12-31

[中文报告](docs/v1.6.1/REPORT_CN.md) · [命令与重放](docs/v1.6.1/REPRODUCE.md) · [提交复核](docs/v1.6.1/binding.md) · [第三套压力检查](docs/v1.6.1/challenge.md)

[三组真实实测](docs/v1.6.1/trial/REPORT_CN.md) · [九次会话计量](docs/v1.6.1/trial/sessions.csv)

三道新开源历史缺陷中，原生 Codex、V1.5 与 V1.6.1 均修复 3/3，并通过第三套边界检查。新策略相对原生合计总 Token 少 41.66%，未缓存输入少 39.32%，耗时少 18.36%，工具调用从 14 次降至 4 次。相对 V1.5 的总 Token 收益集中在一题，跨项目修复率增益未证实。

新增可选命令 `repair-assist` 和 `check-repair`。修正空白行定位和多配置位宽校验后，V1.6 四组旧答卷事后均通过 6/6。下方原始记录保留。独立离线单点搜索仅在五道开源题中修复 1 例，学习排序未增加通过数。默认流程不变。

## AICFlow V1.6 · 冻结探针策略与四组实测 · 2026-12-31

[中文研究报告](docs/v1.6/REPORT_CN.md) · [使用与离线复核](docs/v1.6/REPRODUCE.md) · [24 次会话](docs/v1.6/trial/sessions.csv) · [补丁复核](docs/v1.6/patch-review.md)

新入口 `python -B aicflow active --help` 可从已有检查点选择一个探针。六个合成留出族上，学习策略命中 59/204，固定规则命中 23/204。在另六个公开历史缺陷上，V1.5 保持了原生组的通过数，总 Token 少 60.51%，六题均更快。V1.6 学习组少通过一题，未达到预登记目标。保留研究入口与全部负结果，默认流程不变。

## AICFlow V1.5 · 从首错位提取调试证据 · 2026-12-30

[实测与边界](docs/v1.5/REPORT_CN.md) · [Agent 设计与示例](docs/v1.5/DESIGN_CN.md) · [用法和复核](docs/v1.5/REPRODUCE.md) · [逐次计量](docs/v1.5/sessions.csv)

新增可选入口 `python -B aicflow focus --help`。六个新建多文件合成故障中，同一模型获得证据后逐题提交了与原生组相同的补丁，合计总 token 少 77.90%，端到端耗时少 42.86%。这些小工程共享测试框架。另在 12 个历史开源仓库离线复核，首包少 2.47%，首错附近的完整观测窗口少 32.15%，没有新测这些仓库上的模型速度。保留默认流程。

## AICFlow V1.4 R6 · 按需读取与跨项目验证 · 2026-12-30

[实测报告](docs/v1.4/r6/REPORT_CN.md) · [使用与复核](docs/v1.4/r6/REPRODUCE.md) · [12 个真实会话](docs/v1.4/r6/sessions.csv)

新增可选入口 `python -B aicflow inspect-project --help`，按检查点与源码行读取证据，标注采样变化和可能的驱动位置。六个新开源项目各复现一个历史缺陷。两组共享仿真工具，均通过 6/6。预加载摘要后，六题命令合计少 73.17%，五题总 token 更少，合计少 25.70%。三题更快，合计耗时少 1.91%。两项跨项目方向检验和整批门槛均未通过，保留研究入口，默认流程不变。

## AICFlow V1.4 R5 · 多文件 RTL 与自然缺陷 · 2026-12-30

[实测报告](docs/v1.4/r5/REPORT_CN.md) · [复核与使用](docs/v1.4/r5/REPRODUCE.md) · [12 个会话](docs/v1.4/r5/sessions.csv)

新增可选命令 `python -B aicflow brief-project --help`，按文件清单生成带行号的 RTL 片段和首错观测。对来自四个 GitHub 所有者的六个开源仓库，各复现一个历史缺陷。原生 Codex 与增强组都通过 6/6。增强组在六题上均减少了命令，合计少 54.84%，总 token 少 24.75%，总耗时少 3.87%。五个多文件项目中仅两个更快。剔除同一所有者的两个高收益项目后，其余四题合计只省 21 个 token。整批未达到预登记效率门槛，默认流程不变。

## AICFlow V1.4 R4 · 四项目真实配对 · 2026-12-30

[实测报告](docs/v1.4/r4/REPORT_CN.md) · [使用与复核](docs/v1.4/r4/REPRODUCE.md) · [八个会话](docs/v1.4/r4/sessions.csv)

新增可选命令 `python -B aicflow brief --help`，在调试前整理规格、编号 RTL 和首错观测。四个小型 RTL 注入故障上，原生 Codex 与增强组各修好 4/4。增强组总 token 减少 76.01%，未缓存输入减少 34.53%，总耗时减少 44.38%。整批达到预登记数值门槛，逐题全部达标 2/4。探索结果限于这批样本，默认流程不变。

## 原生 Codex 配对小试 · 2026-12-30

[实测报告](docs/v1.4/native-pilot/REPORT_CN.md) · [脱敏回执](docs/v1.4/native-pilot/receipt.json) · [只读复核](docs/v1.4/native-pilot/verify.py)

后续获准的公开项目首对未达到效率门槛，按约定停止。原生和 R3 增强组提交相同的正确修复，均通过 120 个公开和 2,400 个额外检查点。增强组输入多 2.44%，未缓存输入多 4.54%，工具次数持平。其余两题未运行。下方各轮结论保留各自试验时点的状态。

## AICFlow V1.4 R3 · 2026-12-30

[实测结果与论文依据](docs/v1.4/r3/REPORT_CN.md) · [两次仿真检查补丁](docs/v1.4/r3/REPRODUCE.md) · [R2 对照](docs/v1.4/r2/REPORT_CN.md)

新增可选 RTL 诊断入口 `python -B aicflow diagnose --help`。在 18 个开源模块注入位置上，严格前五从 7 个提高至 15 个。合成组未过线，两例自然缺陷均未进前五。高成本搜索仅限离线研究。需要先看故障再提交补丁时，用 `python -B -m tools.v14r3.pair` 分两步核对全部公开检查点。默认流程保持原样，尚未进行原生 Codex 同预算对照。

## AICFlow V1.3 离线实验收口 · 2026-12-20

[收口报告](docs/v1.3/closure/REPORT_CN.md) · [指定信号的静态排查和复跑](docs/v1.3/closure/reproduce.md) · [历史实验](docs/v1.3/README.md)

725 项回归通过。新结构匿名样本前两包交付 8/32，与上轮方法相同。跨项目泛化未通过验证，原生 Codex 同预算对照未运行。保留默认定位器，新增方法仅供显式调用。

## AICFlow V1.1 工程收口 · 2026-12-20

[Phase 17–18 最终验收](docs/v1.1/phase17-18-acceptance.md) · [脱敏回执复核](docs/v1.1/phase18-verdict.json) · [复现实验规程](docs/v1.1/phase17-final-protocol.md)

**Engineering CLOSED · Offline PASS · Research INCOMPLETE · Phase 17/18 BLOCKED**

工程候选版本 `v1.1.0-rc1`，工程基线 `f4d5d89`。完整的[分支收口状态](docs/v1.1/v1.1-closure-status.md)和[待解决研究问题](docs/v1.1/remaining-blockers.md)已归档。六个已见开发缺陷的 Top-1 为 83.33%，MRR 为 0.8336。规格识别的措辞敏感性与跨设计泛化仍待验证。

原 R12/E5 保持冻结。本地及 GitHub Actions 均为 451/451。两轮四次历史会话只覆盖一个缺陷，只有第二轮 D 在预算内完成验证修复，没有合规配对。全池召回 79.29%，低于研究目标 85%。

Task03 的 21 次历史源码查询在相同行次全覆盖下，复用引用让两组累计打印字节减少 33.65%，源码网关请求由 32 次降到 22 次。新方案未启动真实模型，实际 Token 收益未知。

### 历史记录 · 离线验收及第二次配对

[第六轮预登记](docs/v1.1/phase16R-preregistration.md) · [六题结果与消融](docs/v1.1/phase16R-report.md) · [措辞敏感性](docs/v1.1/phase16R-sensitivity.md) · [Phase 17 实测](docs/v1.1/phase17-cd-results.md)

R12/E5 在六个已见开发任务上通过全部五项离线门槛和五项工程目标。Top-1 和 Top-5 均为 5/6，MRR 0.8336，全池 RTL 召回 79.29%。首包命中 5/6，召回 32.26%，两包召回 38.81%。缺波形的 Task02 仍排第 681。

[第二次 C/D 结果](docs/v1.1/phase17-efficiency-results.md) · [预登记](docs/v1.1/phase17-efficiency-protocol.md) · [脱敏审计](docs/v1.1/phase17-efficiency-audit.json)

**Task03 实测出现一次预算内验证修复，Phase 17 仍未通过。** D 用 337,055 Token、11 次工具调用、137.794 秒，C 用 692,695 Token、25 次调用、176.181 秒。两份补丁各通过 124/124 独立 VCS 阶段。C 超过 50 万 Token 资格线，D 未缓存输入仅降低 16.03%，要求为 25%。按规则早停，未启动后两题和盲测。 R12 冻结，自动化测试 374/374 通过。

### 历史记录 · 第一次配对

**Phase 17 首对早停，V1.1 保持工程候选。** Task03 两组共用 2,090,204 Token，两份补丁均通过 124/124 独立 VCS 阶段，均超出单次 500,000 Token 资格线。D 相对 C 输入降低 8.18%，端到端耗时增加 44.22%。Task02、Task06 及九题盲测未启动。自动化测试 296/296 通过。以下历史结论保留。

## Skills

### `organize-chip-project`

Inspect, create, or conservatively reorganize ASIC, SoC, FPGA, RTL, IP, and DV repositories into an agent-native structure. It adds discoverable project knowledge, execution state, path mapping, and preservation checks without silently deleting or overwriting existing project content.

Example:

```text
Use $organize-chip-project to inspect and safely organize this chip design and verification project into an AI-native repository without losing content or behavior.
```

### `eda-tool-engineering`

Provide a project-independent command interface over a project's `eda.yaml`. Executable adapters cover VCS compile/simulation/regression, URG code and functional coverage extraction, Design Compiler synthesis, and PrimeTime STA. Verdi debug database artifacts are inventoried; the Verdi GUI is not launched. Other listed EDA flows remain planning-only or unsupported until their execution and evidence checks are validated. Generated commands, logs, run manifests, and metrics stay under `runs/`.

Example:

```text
Use $eda-tool-engineering to inspect this project's eda.yaml, validate the environment, and create a dry-run simulation plan.
```

See the [EDA adapter capability matrix](docs/eda-adapter-capabilities.md) for
required inputs and passing evidence, and the [M0 tool capability matrix](docs/tool-capability-matrix.md)
for host installation/license/configuration/test status. Dry-run and planning
results are `NOT_RUN`; they are not verification results.

### `write-agents-md`

Inspect a repository and create or update a concise, evidence-based `AGENTS.md` (80–120 lines, maximum 150) covering sources of truth, paths, commands, modification boundaries, debugging policy, and definition of done.

Example:

```text
Use $write-agents-md to inspect this repository and create an actionable AGENTS.md under 150 lines.
```

### `rtl-ppa-optimization`

The existing PPA campaign skill provides a separate baseline/candidate workflow. R1 routes its EDA command execution through the shared stage runtime while preserving candidate policy. Its target-project PPA and optimization acceptance remain unverified until a project-specific baseline, constraints, and Synopsys evidence are available; an autonomous RTL candidate-generation loop is not implemented here.

### `verification-closure`

Build a traceable Spec → Testpoint → Checker → Coverage plan, add reviewable UVM test scaffolds, and run budgeted regression/coverage campaigns. The included NMAForge DMA campaign passed its configured block and subsystem tests, while closure analysis remains open for five unimplemented error-coverage bins and missing checker counters. See [Milestone 2](docs/milestone2/README.md) and the [generated DMA plan](docs/milestone2/nmaforge_dma/verification-plan.md).

The two skills work together: `organize-chip-project` establishes the repository's knowledge and execution surfaces, while `eda-tool-engineering` supplies the reproducible EDA execution layer. When an organized project contains `eda.yaml`, the organizer directs the agent to use the EDA skill rather than creating a competing flow.

The R1 unified runtime preserves `eda.py` and `rtl_ppa.py` while routing EDA
and PPA tool commands through a shared Stage Input/Result contract. The
repository-root `./aicflow` wrapper composes sequential VCS/URG and DC/PrimeTime
stage graphs, supports dependency-aware `--from`/`--to`, verified checkpoints,
resume, and bounded log excerpts. See
[`docs/architecture/unified-execution-contract.md`](docs/architecture/unified-execution-contract.md)
for the implemented interface and limitations. The Python mock demo is not
Synopsys validation; licensed smoke evidence is reported separately.

## Install

Copy or symlink the skill directories into `${CODEX_HOME:-$HOME/.codex}/skills/`:

```text
skills/eda-tool-engineering
skills/organize-chip-project
skills/write-agents-md
skills/rtl-ppa-optimization
skills/verification-closure
```

Restart or reload Codex skill discovery if the new skills are not visible immediately.

## Safety model

- Existing project content is inventoried before structural migration.
- Existing files are not overwritten by the project scaffold.
- Physical moves require path-consumer mapping and proportionate regression checks.
- EDA commands are planned or run in dry-run mode by default.
- Real tool execution requires explicit `--execute` and valid local tools, licenses, libraries, PDKs, and project configuration.

Tool availability and a generated command plan do not prove design correctness or signoff. Always review project configuration and verification evidence.

## Python tests

The Python-only test dependencies are listed in `requirements-test.txt`:

```bash
python3 -m pip install -r requirements-test.txt
python3 -m pytest -q tests
```

These tests use fake EDA executables where needed; they do not require a
license and do not count as Synopsys tool validation.

## AICFlow V1.0 Autonomous RTL Debugging — 正式工程收口

The V1.0 development branch adds a local independent Codex execution adapter
on top of the M4.1 evaluator contract. It uses isolated fresh sessions,
profile probes, a controlled original-seed VCS gateway, structured diagnosis
and frozen candidate records. The matched pilot and subsequent six-task campaign have real independent
model and VCS evidence. The campaign also records budget failures, semantic
review receipts, and product regression qualification.

See the Chinese [Phase 1–2 report](docs/v1.0/phase1-2-report.md) and
[Phase 0–10 release gate](docs/v1.0/release-report.md), and the
[six-task repeated campaign](docs/v1.0/campaign-report.md). Run
`python -m runtime.agent_launcher --help` for the local subscription-backed
launcher and `python -m runtime.experiment_plan --help` for the offline
matched-run planner. Private source, model transcripts, auth and answer
keys belong outside the repository.

V1.0 已完成六项独立缺陷、78 次真实独立模型会话及统一高预算 36 次有效 A/B 对照。Phase 8 的 NMAForge 四份产品快照三 seed 全部达到原 100% applicable compute coverage，36 项产品目标与 372 个挑战重新验证阶段实际通过；DSM 和 NutShell 代表性候选产品配置通过。Phase 9 对原会话、原始复现与候选收据重新审计。Python 自动化测试 177/177，正式发布门禁 PASS。

- [最终发布清单](docs/v1.0/final-release-checklist.md)
- [NMAForge 覆盖闭合](docs/v1.0/nmaforge-coverage-closure.md)
- [实验完整性审计](docs/v1.0/experimental-integrity-audit.md)
- [Token 分析](docs/v1.0/token-cost-analysis.md)
- [失败案例与复现客户端修复](docs/v1.0/failure-case-analysis.md)
- [V1.1 技术可行性（设计提案）](docs/v1.0/v1.1-feasibility.md)

复核既有实验使用 `python -m runtime.integrity_audit --help`，无需新建模型会话。

## AICFlow V1.1 Hardware-Aware RTL Debugging — Phase 0–2

离线 Profiling、确定性日志证据抽取与 pyslang RTL AST / Signal Dependency Graph
的实现入口和实际六任务验收见 [Phase 0–2 报告](docs/v1.1/phase0-2-report.md)。

V1.1 波形智能、跨周期回溯、预算选择、轻量 Agent 接口和 15 项基准扩展
见 [Phase 3–8 验收报告](docs/v1.1/phase3-8-report.md)。

## AICFlow V1.1 — Phase 9 工程候选

- [技术架构与算法](docs/v1.1/architecture.md)
- [历史 Token Profiling](docs/v1.1/token-profiling.md)
- [受控实验设计及复现命令](docs/v1.1/experiment-design.md)
- [Phase 9 实际实验结果](docs/v1.1/experiment-results.md)
- [离线定位与消融](docs/v1.1/ablation-study.md)
- [失败分析](docs/v1.1/failure-analysis.md) · [剩余阻塞](docs/v1.1/remaining-blockers.md) · [工程验收](docs/v1.1/release-checklist.md)

Phase 9 采用保守的累计预算配对门禁，真实实验已在四次独立会话后停止。
结果与研究目标逐项报告，V1.1 保持工程候选状态。

## AICFlow V1.1 — 第二轮 Phase 10–17

- [逐层失效审计与固定方案](docs/v1.1/phase10-17-design.md)
- [两轮真实离线消融、上下文重放与 Phase 17 门禁报告](docs/v1.1/phase10-17-report.md)

新版多起点依赖分析将六个开发任务的相关 RTL 召回由 34.64% 提高到
79.29%，完整排序 Top-5 与 MRR 未通过新离线启动门槛。批量查询、精确引用
去重和图缓存已通过真实公开任务的离线复测。Phase 17 已登记实验计划，
门禁阻止本轮新增真实模型会话。

## AICFlow V1.1 — 第三轮离线 Phase 16A–16G

[工程收口与复现入口](docs/v1.1/v1.1-closure-status.md) · [排序失败审计](docs/v1.1/phase16A-ranking-forensics.md) · [固定池消融](docs/v1.1/phase16F-ablation.md) · [证据选择](docs/v1.1/phase16E-evidence-selection.md) · [五项正式门槛](docs/v1.1/phase16G-offline-closure.md) · [Phase 17 历史预登记](docs/v1.1/phase17-revised-plan.md)

第三轮固定 R9/E4 召回 79.29%、Top-5 1/6、MRR 0.0946；初始包命中1/6、
初始召回4.17%、两次命中2/6，214/214 自动化测试通过。R8 同池实验
Top-5 2/6、MRR 0.1057，保留全部负面结果。Phase17 启动门槛失败，
本轮仅登记计划、未启动独立模型会话。

## AICFlow V1.1 — 第四轮离线 Phase 16H–16L

[第四轮预登记](docs/v1.1/phase16H-L-preregistration.md) · [实际实验和验收结果](docs/v1.1/phase16H-L-report.md)

R10/E4-trace 接入公开 Checker、事务身份、位差和局部反事实，修复异常投影、时间关联及融合元数据传递。六个开发任务同池实验 Top-5 1/6、MRR 0.0800、RTL recall 79.29%，初始证据命中2/6、召回20.83%，两次查询命中3/6，全量226项测试通过。Phase17 仍 **BLOCKED_OFFLINE_GATE**，本轮实际新模型会话0。

## AICFlow V1.1 — 第五轮离线 Phase 16M–16Q

[预登记](docs/v1.1/phase16M-Q-preregistration.md) · [冻结评价](docs/v1.1/phase16M-Q-report.md) · [观测缺口](docs/v1.1/phase16O-observability-gaps.md)

R11/E1 采用公开局部证据与事务对照的分级晋级，无合格证据时精确回退 single-temporal。六题 Top-5 2/6、MRR 0.1487、RTL Recall 79.29%，初包3/6、24.17%，全部239项自动化测试通过。真实六题没有合格晋级证据，乐观上界仍低于门槛，Phase17 维持 BLOCKED_OFFLINE_GATE。
