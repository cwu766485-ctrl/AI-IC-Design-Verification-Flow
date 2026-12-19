# V1.0 Phase 0 基线审计

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

审计日期为 2026-12-19。V1.0 开发分支为
`aicflow-v1.0-autonomous-rtl-debug`，起点为已推送的
`feature/m4-independent-blind-debug-closure`（完整提交
`abff293ebca3a3d69ca85e9ba7b3d27f6eb95756`）。
通过 `git status --short --branch`、`git branch -avv`、
`git log -5 --oneline` 和 `git ls-remote --heads origin`
核实本地与远程起点一致。原分支及 main 保持原引用。
开发范围限于 Flow 仓库，三套外部硬件工程保持原状态。

## 已有能力与复用关系

| 基线模块 | 已有能力 | V1.0 复用方式 |
|---|---|---|
| README、五个 skills | 工程组织、EDA、验证、PPA 工作流、入口说明 | 保留既有公开入口 |
| blind_debug_benchmark.py | 结构化诊断精确评分、单独答案、输入哈希 | 继续使用同一评分合同 |
| independent_blind_debug.py | 六挑战准备、复现、handoff、freeze、候选差异检查、可靠仿真结果判定、回归门禁和对照比较 | 作为受信评价器，扩展兼容的仅诊断冻结与诊断阶段比较 |
| optimization_readiness.py | EvidenceWorkflowRunner 按日志收集证据并输出确定性动作建议 | B 组直接提供原实现 |
| stage_runtime.py | Stage Input/Result v1、进程超时、哈希、DAG 校验、原子写入及缓存锁 | B 组提供原运行时；后续候选仍由既有 M4 评价器推进 |
| flow_engine.py / eda_runtime.py / aicflow | 拓扑顺序、checkpoint、resume、依赖及阶段预算 | 保留原 EDA DAG，引入独立 Agent 运行层 |
| rtl_ppa.py / autonomous_optimizer.py | 快照、候选门禁、预算、性能分析 | 保留已有模块，本轮不扩展 PPA |
| tests | M4.1 143 项 Python 自动化测试 | 运行全量并新增 V1.0 Runtime 测试 |

Stage Runtime 的 EDA 执行、仿真计数和缓存命中与模型调用、模型 Token
是不同的测量对象。R1 DAG 的状态与工件合同继续有效。
历史 M4.1 文档保持原审计状态，V1.0 文档记录后续进展。

## 六个 Challenge

| ID | 工程 | 来源 | M4.1 VCS 复现 | V1.0 哈希复核 |
|---|---|---|---|---|
| task01 | NMAForge | 历史缺陷重建 | PASS | PASS |
| task02 | NMAForge | 历史缺陷重建 | PASS | PASS |
| task03 | NMAForge | 历史缺陷重建 | PASS | PASS |
| task04 | DSM TX | 历史缺陷 | PASS | PASS |
| task05 | DSM TX | 注入变异 | PASS | PASS |
| task06 | NutShell Cache | 历史缺陷 | PASS | PASS |

V1.0 实际检查六个 packet 的文件集合和 SHA-256、评价配置封签、
预先固定的答案文件哈希及 M4.1 baseline 记录（6/6）。
该六项表格中的 VCS 复现来自 M4.1，V1.0 真实模型 Pilot 选择 task04
另行调用 VCS。task04 的已有原种子、定向、隐藏随机及 14:8 gearbox
block 回归在 M4.1 已有已知修复对照证据。全产品 UVM/XPM 尚未闭合。
没有纳入变异样本来替代首个真实历史缺陷实验。

基线遗留问题包括独立 Agent 启动与隔离、冻结后的评分、匹配预算、
独立补丁验证、全产品 mandatory 回归、语义完整性审查、完整 A/B 遥测。
详见 [M4.1 审计](../milestone4/remaining-blockers.md)；
V1.0 解除情况由 [剩余阻塞](remaining-blockers.md) 更新。
