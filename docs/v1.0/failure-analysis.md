# 失败与限制分析

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

| 观察 | 处置 |
|---|---|
| Codex 不在 PATH | 从已安装 VS Code Server 扩展定位真实 executable |
| CLI profile 初次无法读取自身二进制 | 加入其安装目录的只读许可，再次主动验证 |
| 无网络沙盒无法访问 VCS 本机 license | 使用相同的固定公开快照 VCS gateway；维持模型网络禁用 |
| 首次真实会话超过 40,000 Token | 保留超预算 BLOCKED 记录；不评分，不改变该记录；重新预登记 A/B 统一预算 |
| 两组历史精确 RCA 得分均 0/6 | 保留原合同结果，分开报告 challenge-scoped 替代修复的语义及实际回归 PASS |
| 完整产品回归范围缺失 | 标明 generic 公开挑战范围及 XPM/UVM 残余条件 |
| Token 硬限和实际计费无可靠实时接口 | 结束遥测核验，超限作废，费用 UNKNOWN；不自动执行 36 次模型运行 |

没有删除或改写历史失败、私有原始模型事件、已冻结诊断、候选
或私有日志。根因、修复和评分的具体内容仅留在受信评价器。
