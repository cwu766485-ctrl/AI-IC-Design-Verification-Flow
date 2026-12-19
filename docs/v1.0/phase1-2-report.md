# AICFlow V1.0 Phase 0–2 工程总结

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

**阶段结论：Phase 0 PASS；Phase 1 Pilot PASS；Phase 2 Pilot PASS，
六任务完整验收 BLOCKED。**

M4.1 关键技术阻塞已在本地解除。通过 VS Code 内置真实 Codex CLI
和现有 ChatGPT 登录，启动了独立非交互式会话；网络和文件系统
权限探针真实通过。两组独立任务产生了自己的诊断及修复文件，
经过哈希冻结后才评分。两组均成功复现原本失败的 VCS seed，
并提交了挑战范围内可通过全部配置回归的候选补丁。

本轮先执行预算预试验，因实际 Token 超限保留为 BLOCKED。
重新预登记预算后进行完整匹配 A/B，二者都正常退出。
实际独立修复存在一个不同缺陷、两个独立会话、一个相同补丁哈希。
两组严格历史根因评分均为 0/6，替代修复对公开 generic 规格的
语义及真实 VCS 证据通过。完整产品范围及五个剩余任务尚未独立验证。
不能把两次运行当作两个不同的缺陷，也不能从一对实验推断
研究结论。

## 已完成交付

- [基线审计](baseline-audit.md)
- [架构](architecture.md)
- [独立运行时](independent-agent-runtime.md)
- [隔离审计](isolation-audit.md)
- [自主诊断合同](autonomous-diagnosis.md)
- [Pilot 实验](pilot-experiment.md)
- [剩余阻塞](remaining-blockers.md)
- [Phase 0–7 发布门禁报告](release-report.md)

自动化验证包括 M4.1 原有 143 项测试及 V1.0 新增 Runtime、
Isolation、Budget、Telemetry、Diagnosis、VCS gateway、匹配试验
规划与语义评价门禁测试。完整 Python 测试结果为 170 PASS；
真实模型及真实 VCS 控制证据分别列于 Pilot 及隔离报告。

Phase 3/4 仅完成 task04 的独立候选验证 Pilot。
尚未满足正式进入全六任务、多轮修复和完整产品验证的条件。
Phase 5/6 已具备六任务清单和 36 次重复实验计划，
本轮实际完成一对正式实验。Phase 7 不发布 Tag。
