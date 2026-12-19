# Phase 5 Benchmark 规范

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

一个任务对应一个有证据的独立 RTL 缺陷或受控变异。唯一 ID、
origin（historical / mutation）、源/规格/测试/日志 SHA-256、
失败 seed、复现 argv、封签和私有回归计划须在模型运行前登记。
对应评分键由评价器持有，测试与参考模型保持原始行为。
独立模型只获取 [M4.1 定义的公开 packet](../milestone4/benchmark-methodology.md)。

当前库存六项（5 历史缺陷，1 注入变异），详情及来源见
[基线审计](baseline-audit.md) 和 [M4.1 任务目录](../milestone4/pilot-task-inventory.md)。
单个缺陷的不同 arm、seed 或重复会话均不增加缺陷数量。
Pilot 实际独立覆盖一个真实 DSM TX 任务，两个会话。

后续扩展到 15 项及更大规模前，新增样本须有真实来源、可复现失败、
独立参考行为和经过资格测试的隐藏/mandatory 回归。
优先考虑 FSM、AXI 握手、背压、流水对齐、算术精度、FIFO、
Cache 一致性、dirty writeback、仲裁、reset、依赖与边界条件。
类别清单仅为采集范围，任务纳入要以实际证据核实；
历史缺陷、注入变异、阴性对照分层统计。
