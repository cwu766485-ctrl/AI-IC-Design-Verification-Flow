# Phase 6 实验设计

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

研究问题是在同模型、推理强度、RTL 输入、仿真环境、预算和评分下，
额外的 AICFlow skills、Stage Runtime、确定性证据收集对 RTL
自主调试的正确性和成本有什么影响。

| 条件 | A | B |
|---|---|---|
| Codex model/effort、会话预算 | 相同 | 相同 |
| 封签 RTL、规格、TB、日志、seed | 相同 | 相同 |
| Shell 文件权限和 VCS 原始复现网关 | 相同 | 相同 |
| AICFlow skills/runtime/collector | 无 | 有 |
| 私有评分和候选回归计划 | 相同 | 相同 |
| 独立会话与输出目录 | 各自独立 | 各自独立 |

实际试验先使用一个历史缺陷登记 A/B。下一阶段建议在确认
账号费用及额度之后，六任务各三次两组运行。计划生成器按照
任务、重复、arm 输出 36 个独立计划 ID，交替 arm 顺序，并
匹配模型、effort 和预算。比较时固定 packet、score 和 plan hash，
禁止复用上下文，拒绝重复 session ID、未知遥测和预算超限样本。

保留分母和失败样本，历史与变异分层。
按缺陷聚合各 arm 重复结果，再报告跨缺陷不确定性；
单个缺陷的一对试验仅支持描述性对照。当前真实数据见
[Pilot 实验报告](pilot-experiment.md)。
