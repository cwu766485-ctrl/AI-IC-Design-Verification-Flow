# V1.1 第四轮离线实验预登记

第三轮冻结代码 7634990。全部六个 development 任务重新生成的 R0–R9 排名及完整证据查询结果与第三轮一致。第四轮继续使用该候选池和原始源码范围，R5 逐行完全相等是运行条件。

- R10 为唯一正式候选，E4-trace 为正式证据选择模式。固定 24 seeds、dynamic control、原候选 200 条装包上限、12,000 bytes investigate 和 16,000 bytes L2 预算。
- R10 flat base = 0.5 R8 score + 0.5 single-temporal score。出现公开证据 anchor 时，0.35 base + 0.65 最大 trace 支持。Trace score = anchor strength × executable-location factor / (1 + depth/2)，不确定路径乘 0.85。Checker 直接映射强度 1、checker-local 关联 0.75、事务 producer 关联 0.65 × 旧 seed strength、明确异常 1。未映射/无法观察保持未知。位掩码范围最多逐位追溯 8 位，其余使用完整信号。局部 MUX 反事实假设最多加 0.10。
- E4-trace 保持 E4 的预算份额，优先级为 (0.75 rank priority + 0.25 trace score) × exact-line novelty / (1 + 0.15 × block count)。R9 原始多样性惩罚保留用于对照，R10 不再按逻辑块重复压低排序。
- 对照 R0–R10，同池独立消融 checker、transaction、anomaly、counterfactual，同排名 E0–E4 与 E4-trace。保留历史负结果；生成完成并冻结哈希后才由 evaluator 读取 development annotations。不得使用 held-out。
- 原五项门槛与附加工程目标均保持。Phase17 继续 plan-only。实际模型会话 0，实际模型指标 NOT_RUN。
- 固定配置一次运行，记录六任务、输入、实现、输出哈希。离线模型不可观测指标不得由字节量换算成实际 Token。

