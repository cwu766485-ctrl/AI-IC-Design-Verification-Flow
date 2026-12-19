# AICFlow V1.0 Phase 0–7 发布门禁

2026-12-19，本轮延续 M4.1 与 V1.0 Pilot，使用实际独立 Codex 会话和本机已有 VCS、Verilator、Picker/Toffee、XPM 环境。正式发布状态 **BLOCKED**，开发分支继续积累真实评价证据。

| Phase | 实际结果 | 状态 |
|---|---|---|
| 0 基线与版本管理 | abff293 → 2b6fdbe → 本轮开发；历史工程保留 | PASS |
| 1 Independent Agent Runtime | 60 次独立会话与隔离探针，39 次符合执行预算及证据要求 | PASS |
| 2 Autonomous RCA | 六任务全部有合格 A/B 冻结诊断，39/39 通过新增语义评审 | PASS |
| 3 Autonomous RTL Repair | 合格会话 38/39 生成补丁，冻结、源码范围检查与候选回归进行 | PASS（生成）；回归见 Phase 4 |
| 4 Verification-Guided Repair | 真实 VCS 配置门禁与产品级回归，具体收据见下表 | BLOCKED（尚待全部收据） |
| 5 Real-World RTL Benchmark | 六任务，5 历史、1 变异，60 次故障复现 | PASS |
| 6 A/B Experiment | 36 次原计划及 24 次补充全部实际运行，18 对满足各自预算匹配 | PASS（执行）；NOT_COMPARABLE（总体） |
| 7 Release | 工程总结、结果保留和发布门禁 | BLOCKED |

## 验收与证据

| 验收项 | 当前状态 |
|---|---|
| 原有 Python 测试与新增 Runtime/评分/统计测试 | PASS（见实际测试记录） |
| 六个原始失败快照复现 | PASS（6/6；60/60 实际独立复现） |
| 真正独立会话与隔离 | PASS（60/60） |
| 六任务实际独立 RCA | PASS |
| 独立 A/B Pilot 和 36 次重复运行 | PASS（实际运行） |
| 统一低预算全部匹配 | NOT_COMPARABLE（8/18 对合格） |
| 真实自主修复示例 | PASS（已保存冻结候选的实际配置回归和语义审查） |
| 完整产品 mandatory regression | BLOCKED（仍有 NutShell 全系统组合门禁待收据） |
| 隐藏测试及失败记录完整性 | PASS（封签、私有工作区与独立 evaluator） |
| 研究级跨缺陷统计 | PASS（分层描述性计算）；NOT_COMPARABLE（总体） |
| 成本与首次内部故障周期真值 | UNKNOWN |
| 工程文档 | PASS |
| v1.0.0 Tag | NOT_RUN |

详细结果见 [六任务实验](campaign-report.md)、[产品回归](product-regression.md)、[语义评审](semantic-review.md)、[统计](experiment-statistics.md) 及 [阻塞](remaining-blockers.md)。本轮只执行既有工程测试及设计验证框架完善，未开展 Multi-Agent、Formal、PPA 或 RTL-to-GDS 新功能开发。
