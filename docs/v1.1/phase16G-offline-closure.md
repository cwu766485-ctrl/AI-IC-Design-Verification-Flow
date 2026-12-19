# Phase 16G 离线验收与候选冻结

冻结正式候选为 R9/E4、24 起点、动态控制开启；该策略在最终生成与评价前注册。
最终运行代码 commit `5a42f49`，同一 `HardwareDebug` 正常入口、同一参数和候选生成方式完成
六任务真实公开数据离线评估。其他算法结果单独报告，没有按开发任务选择最佳方法拼接候选。

## 正式五项启动门槛

| 指标 | 原 R5 基线 | 预登记 R9/E4 | 原门槛 | 判定 |
|---|---:|---:|---:|---|
| Top-5 | 0/6 | 1/6 | ≥4/6 | FAIL |
| MRR | 0.0398 | 0.0946 | ≥0.40 | FAIL |
| Relevant RTL Recall | 79.29% | 79.29% | ≥70% | PASS |
| Task02 日志压缩 | 99.43% | 99.43% | ≥95% | PASS |
| 精确引用错误 | 0 | 0 | 0 | PASS |

原 R5 门禁保留为 FAIL、FAIL、PASS、PASS、PASS。R8 最终 Top-5 2/6、MRR 0.1057，
没有达到正式门槛，且不是本轮正式候选。固定最终排名无法申请新 Phase 17 真实模型实验预算。

## 额外工程门槛

| 指标 | 目标 | R9/E4 | 判定 |
|---|---:|---:|---|
| Top-1 | ≥2/6 | 0/6 | FAIL |
| Initial Packet Hit | ≥4/6 | 1/6 | FAIL |
| Initial Packet RTL Recall | ≥30% | 4.17% | FAIL |
| Hit Within Two Queries | ≥5/6 | 2/6 | FAIL |
| Evidence Redundancy | ≤10% | 0% | PASS |

冗余同时核查前两次实际本地工具输出的精确 RTL 字节重复及所有 item ID/内容重复，皆为零。
214/214 自动化测试通过。新的 15 项回归包含排序身份一致、冗余融合、显式采样合同、证据预算、
配置误配和冻结文件篡改等检查，旧199项保持通过。合成 RTL 使用真实 elaborated AST 和明确采样 witness，
单独报告、未混入六任务指标。

## 绑定与完整性

`runtime/phase16f.py generate` 只读 development 公开输入并输出完整排名和精确证据。
`generation-freeze.json` 绑定代码 Commit、runtime Python 文件 SHA-256、catalog、旧冻结基线、
候选策略及每个生成的任务文件 hash。`evaluate` 首先逐项验证上述 hash，再读取开发标注及设计分组，
将原评价指标、折叠验证结果、任务配置 hash 写入独立 summary，并由 `freeze.json` 封签。

`runtime/phase17.py` 针对 Phase16G 显式读取注册的 R9/E4，重新使用原五项阈值计算，保留 R5 独立判定。
计划生成时验证完整 generation/evaluation 封签、候选原始 source span 身份、相同候选池大小、
实际分析配置的规范化 SHA-256、原 catalog 开发集输入配置 hash 及实际分析代码 hash。
计划同时绑定各任务 R9 排名 hash、实际运行时策略和正式 gate。原公开配置未修改；离线运行的配置为
公开配置加固定策略，未来真实运行须使用同一派生配置。Phase16G 计划明确为 plan-only，现有
Phase17 的 launch 路径无法使用本轮计划启动任何真实会话；原 Phase9/16 的门禁保持，未被替换为降低阈值的规则。

本轮工程可交付为 V1.1 离线候选版本，研究验收未通过。具体实验及局限见
[Phase 16F](phase16F-ablation.md) 和 [Phase 16E](phase16E-evidence-selection.md)。
