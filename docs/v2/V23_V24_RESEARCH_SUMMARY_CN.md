# AICFlow V2.3 与 V2.4 前端验证报告

2027 年 1 月 1 日，在 Rocky Linux 8.10 WSL2 上补跑。起点是 aicflow-v2.3 的 39ae4fd，来自 8082077 基线。F 盘守卫阈值为 20 GB，运行时约有 56.94 GB 可用。新生成结果和旧候选重放结果使用不同标签与目录。现有开发案例全部按已见病例统计。

| 科研问题 | 本轮观察 |
| --- | --- |
| 原生 Codex 的实际表现 | Ibex #907 原生 Sol medium 独立通过 1/1，85,203 token、3 次公开验证预算事件、44.039 秒模型臂时间。 |
| 双模型编排的独立收益 | 同一案例 A 与 B 都通过，B 用 307,144 token、4 次公开事件，模型臂 165.254 秒。未观察到额外成功。 |
| V1.9 是否保留 | 规则生成器保留为可选。C 选中 B 同一补丁，多用 3 次公开验证预算事件。解析、依赖、切片和波形能力继续复用。 |
| 详细反馈的收益 | F0 和 F1 首跑均通过。F2 首跑超预算，复测通过。F1 比 F0 少 172 token，仿真预算相同。 |
| Checker 发现的功能问题 | WB2AXIP 在背压下翻转 TLAST。AXI 适配器故障版首个字节缺失 TLAST，V2.1 和 V2.2 冻结补丁在新序列重复输出 0x1b。Icarus 与 VCS 一致。 |
| Checker 误报 | 基础分类样本 0 个误报、5 个覆盖不足。Ibex 的两份独立通过补丁均保留。历史 Ibex #907 独立失败候选仍被放行。 |
| AICFlow 与 Native Codex | 已送评 A、B、C 都通过 1/1。D 两次超预算，E 未送评。无法得出完整 AICFlow 优于 Native Codex 的结论。 |
| 证据缺口 | 无未见项目盲评、无合格 D/E 配对、无覆盖全协议的检查或形式证明。CVA6 #3107 缺实例镜像。 |
| 下一阶段重点 | 优先压缩规划交接和重复工具上下文，使 D/E 进入相同预算。在冻结本轮新发现后，用预注册的未见项目验证取舍。 |

本轮执行 11 个顶层 CLI 阶段，共有完整计量的组消耗 1,881,482 token。因两次旧路径超限遗失单阶段精确遥测，含这两次的实际总消耗下限为 2,850,711 token。C 继承 B 的模型调用一次。模型费用、服务端内部推理请求数及两个失效阶段的精确 token 缺失。不同模型只按等 token、等时限和实测资源列报。

**R1 判定**。V2.3 已补齐 R1 的 A/B/C 及反馈跑测，当时 D 未通过预算门槛。V2.4 已通过 Checker 单元测试及双仿真器开发集回归。后续 R2 补齐 D 和 E 的预算内独立评测，详见末节。

[统一实验协议](V23_EXPERIMENT_PROTOCOL.md) · [Baseline](V23_BASELINE_REPORT.md) · [V1.9 消融](V23_RULE_ABLATION.md) · [反馈消融](V23_FEEDBACK_ABLATION.md) · [Checker 设计](V24_HARDWARE_CHECKERS.md) · [Checker 验证](V24_CHECKER_VALIDATION.md) · [开发集回归](V24_INTEGRATION_REPORT.md) · [资源回执](results/v23/resources.json)

## 后续复验

R1 之后新增独立记录的紧凑规划复跑。D 以 284,999 token 满足原上限，D 和 E 均通过独立官方评分。R2 的全部结果及超预算样本见 [Ultra 诊断与预算复验](V23_V24_R2_COMPACT_RESULTS.md)。
