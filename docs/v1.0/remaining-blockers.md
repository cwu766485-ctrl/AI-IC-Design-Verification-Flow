# V1.0 剩余阻塞与解除路径

| 项目 | 状态 | 解除条件 |
|---|---|---|
| M4.1 独立 Agent execution | PASS（Pilot） | 已通过本机 Codex 订阅后端完成两次真实独立运行及隔离探针 |
| 真正独立诊断/修复冒烟 | PASS（task04 挑战范围） | 两组独立冻结，候选完整 block 回归与语义评审通过 |
| 历史 Ground Truth 精确根因命中 | FAIL | 两个替代修复均未命中旧精确键；需先固定跨实现等价根因的盲化评审准则，禁止回头改写本次旧评分 |
| Token 硬预算 | BLOCKED | Codex JSONL 只在回合结束报告 Token；现有 post-turn 超限作废，若需逐请求硬限需具有明确最大输出与累计预算控制的模型接口 |
| 六个任务全部独立诊断/修复 | BLOCKED | 已有六个 packet/原失败证据；尚有五个未完成独立评价，需在确认当前订阅可用额度及费用政策后分批执行 |
| DSM TX 产品级 UVM 和 XPM | BLOCKED | 目前真实 candidate 仅 generic challenge 的配置回归闭合；补充产品 UVM/真实 XPM 及独立语义审查 |
| NMA 全 CCL 回归、NutShell 原 Picker/Toffee/Verilator coverage | BLOCKED | 保持既有源绑定计划，补齐运行工具及参考资格 |
| 多轮 Verification-Guided Repair | NOT_RUN | Pilot 一次候选即通过所有配置阶段；后续可仅反馈允许的公开开发测试，最终隐藏 gate 单次冻结评价，研究 3/5 次上限的差异 |
| V1.0 Extended 15 任务 | NOT_RUN | 先完成现有六任务真实独立闭合，扩展新增来源必须有实际 RTL 和历史/变异证据 |
| 36 次 matched A/B 系统试验 | NOT_RUN | 已生成等预算 36 次计划，实际只完成一对。余额、收费和适当重复规模需确认后分批执行 |
| 研究结论 | NOT_COMPARABLE（总体） | 单个缺陷的一对数据只支持描述性对照 |
| V1.0 正式 Release / Tag | BLOCKED | 六任务独立结果、完整回归范围、重复实验及发布矩阵未满足，禁止发布 v1.0.0 |

M4.1 既有历史记录保持有效。依赖未验证的额外账号、付费 API、
模型服务购买、全产品验证和研究规模扩展没有在本轮擅自进行。
所有失败尝试，包括超预算预试验、VCS 沙盒 license 失败及
私有回归配置的历史失败尝试均保留。
