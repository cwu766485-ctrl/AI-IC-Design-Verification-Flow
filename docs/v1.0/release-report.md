# AICFlow V1.0 Phase 0–7 发布门禁

2026-12-19，本轮延续 M4.1 与 V1.0 Pilot，使用实际独立 Codex 会话和本机已有 VCS、Verilator、Picker/Toffee、XPM 环境。正式发布状态 **BLOCKED**，开发分支已完成本轮真实评价并保留历史产品覆盖缺口。

| Phase | 实际结果 | 状态 |
|---|---|---|
| 0 基线与版本管理 | abff293 → 2b6fdbe → 本轮开发；历史工程保留 | PASS |
| 1 Independent Agent Runtime | 78 次独立会话与隔离探针，56 次符合执行预算及证据要求 | PASS |
| 2 Autonomous RCA | 六任务全部有合格 A/B 冻结诊断，56/56 通过新增语义评审 | PASS |
| 3 Autonomous RTL Repair | 合格会话 55/56 生成补丁并完成冻结、完整配置回归与源码语义检查 | PASS（六任务挑战范围） |
| 4 Verification-Guided Repair | 55/55 合格生成候选通过配置回归，产品级历史覆盖缺口单独保存 | PASS（配置）；FAIL（产品门禁） |
| 5 Real-World RTL Benchmark | 六任务，5 历史、1 变异，78 次故障复现 | PASS |
| 6 A/B Experiment | 36 次原计划及 42 次统一高预算补充全部实际运行，统一高预算 18 对覆盖六任务三重复 | PASS（执行）；NOT_COMPARABLE（总体） |
| 7 Release | 工程总结、结果保留和发布门禁 | BLOCKED |

## 验收与证据

| 验收项 | 当前状态 |
|---|---|
| 原有 Python 测试与新增 Runtime/评分/统计测试 | PASS（174/174） |
| 六个原始失败快照复现 | PASS（6/6；78/78 实际独立复现） |
| 真正独立会话与隔离 | PASS（78/78） |
| 六任务实际独立 RCA | PASS |
| 独立 A/B Pilot 和 36 次重复运行 | PASS（统一高预算有效匹配 36 次） |
| 统一低预算全部匹配 | NOT_COMPARABLE（8/18 对合格） |
| 真实自主修复示例 | PASS（六任务，55/56 合格会话） |
| 完整产品 mandatory regression | FAIL（NMAForge 历史 80% coverage gate；DSM 与 NutShell 分阶段产品门禁 PASS） |
| 隐藏测试及失败记录完整性 | PASS（封签、私有工作区与独立 evaluator） |
| 研究级跨缺陷统计 | PASS（分层描述性计算）；NOT_COMPARABLE（总体） |
| 成本与首次内部故障周期真值 | UNKNOWN |
| 工程文档 | PASS |
| v1.0.0 Tag | NOT_RUN |

详细结果见 [六任务实验](campaign-report.md)、[产品回归](product-regression.md)、[语义评审](semantic-review.md)、[统计](experiment-statistics.md) 及 [阻塞](remaining-blockers.md)。本轮只执行既有工程测试及设计验证框架完善，未开展 Multi-Agent、Formal、PPA 或 RTL-to-GDS 新功能开发。
