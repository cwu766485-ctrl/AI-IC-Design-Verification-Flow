# AICFlow V1.0 Phase 0–7 发布门禁

本报告记录 V1.0 开发分支的实际可复现进度。
正式版本发布仍为 **BLOCKED**，暂不创建 v1.0.0 Tag。

| Phase | 实际结果 | 状态 |
|---|---|---|
| 0 基线与版本管理 | 从 abff293 建立 V1.0 分支；六个 M4.1 packet 封签复核成功 | PASS |
| 1 独立 Agent Runtime | 两次正式真实 Codex 会话及一项超预算预试验；隔离、VCS 请求和 JSONL 遥测有实际证据 | PASS（Pilot） |
| 2 自主 RCA | 两个冻结诊断合法；精确历史根因评分均 0/6，候选挑战语义通过；六任务全面结果缺失 | PASS（Pilot 执行）；BLOCKED（完整） |
| 3 自主 RTL 修复 | 两个独立候选均已冻结，补丁哈希相同；M4 RTL-only 检查通过 | PASS（task04 Pilot） |
| 4 Verification-Guided Repair | 候选分别通过 9/9 真实配置阶段及挑战范围语义审查；无隐藏反馈；多轮与产品验证待闭合 | PASS（task04 Pilot）；BLOCKED（完整） |
| 5 Real-World RTL Benchmark | 六任务 5 历史、1 变异，原 RTL 故障已复现；只完成一个历史缺陷独立评价 | PASS（库存）；BLOCKED（完整） |
| 6 A/B Experiment | 一对同预算、同任务实际试验可比较；36 次实验计划已生成 | PASS（Pilot）；NOT_RUN（36 次完整实验） |
| 7 Release | 本报告和工程文档完成，正式验收未达到 | BLOCKED |

## 发布条件

| 验收项 | 状态 |
|---|---|
| 原有 Python 测试与新增 Runtime 测试 | PASS（170/170） |
| 六个原始失败快照复现 | PASS（M4.1 6/6 已保存，V1.0 task04 独立复现） |
| Phase 1 真正独立会话 | PASS（Pilot） |
| Phase 2 六任务实际独立 RCA | BLOCKED |
| 独立 A/B Pilot | PASS |
| 至少一个挑战范围真实自主修复 | PASS（task04，两个独立候选通过） |
| 完整产品 mandatory regression | BLOCKED |
| 隐藏用例未返还给 Agent | PASS（已执行 Pilot） |
| 研究级重复对照及成本指标 | NOT_RUN / UNKNOWN |
| 实验可追溯、失败案例保留 | PASS |
| 工程总结与开发分支交付 | PASS |
| v1.0.0 Tag | NOT_RUN |

完全验收时才创建正式发布 Tag。现阶段分支保持开发状态；
没有开展 Multi-Agent、Formal、PPA 或 RTL-to-GDS 新开发。
