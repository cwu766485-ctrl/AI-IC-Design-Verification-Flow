# Phase 6 已完成实验数据

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

正式 Pilot 的独立任务数为 1，独立合格运行数为 2，
额外超预算预试验数为 1（不纳入对照）。
实际 A/B 详尽资源与哈希见 [Pilot 结果](pilot-experiment.md)。

| 指标（仅合格 task04 Pilot） | A | B |
|---|---:|---:|
| Reproduction Rate | 1/1 | 1/1 |
| Root Cause Accuracy（历史精确类别） | 0/1 | 0/1 |
| Module / Signal Localization Accuracy（严格命中） | 0/1、0/1 | 0/1、0/1 |
| First Failure Cycle Accuracy | UNKNOWN | UNKNOWN |
| Patch Generation Rate | 1/1 | 1/1 |
| Verified Repair Rate（配置挑战范围） | 1/1 | 1/1 |
| First-Pass Success | 1/1 | 1/1 |
| Regression Failure Rate（配置测试） | 0/1 | 0/1 |
| Token Consumption（总数） | 90,497 | 118,711 |
| Agent Simulation Count | 1 | 1 |
| Agent Wall-clock | 77.039 s | 91.169 s |
| Cost per Verified Fix | UNKNOWN | UNKNOWN |

该对照满足匹配条件，helper 返回 PASS（可比较）。
两组同样获得有效替代修复，B 组在此样本消耗更多可观测资源。
未开展其他五任务的独立试验，也未执行全 36 次重复实验，
因此研究级整体比较结论为 NOT_COMPARABLE。

## 2026-12-19 全任务实验更新

本页上方保留早期 Pilot 原始结果。后续已启动并完成 78 次真实独立会话，含原计划 36 次及统一高预算补充/技术重试 42 次。完整数据与预算分层见 [六任务实验](campaign-report.md) 和 [实验统计](experiment-statistics.md)。
