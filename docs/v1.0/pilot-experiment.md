# Phase 1–6 Pilot A/B 真实实验

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

## 预登记条件

选择已在 M4.1 复现并完成 block 回归计划资格验证的 task04，
它是 DSM TX 的真实历史缺陷。两次独立运行使用相同公开输入、
原始 seed、VCS V-2023.12-SP1_Full64、M4 评分合同、私有回归计划、
相同本机 Codex CLI 0.173.0-alpha.4.1 和 ChatGPT 登录。
CLI 显式模型为 gpt-6.2-sol，reasoning effort 为 medium。
提供商内部 checkpoint 版本未返回，因此为 UNKNOWN。
B 实验多提供既有 AICFlow 16 文件 runtime，实际调用确定性
EvidenceWorkflowRunner（EVIDENCE_COLLECTED，1 个日志事件）。
Stage Runtime 及 skills 在 B 中可用；两组 VCS 经同一个受控
固定输入复现接口，各自执行，未共享仿真日志。

正式对照预算预先固定为每组 250,000 总 Token、25 次可观测工具
调用、2 次实际仿真请求和 240 秒模型墙钟时间。
先 A 后 B 顺序执行以减少两组并发 EDA 竞争。
输入文件集合和逐文件哈希相同，复现脚本 SHA-256 亦相同。
token 上限根据 CLI 回合结束遥测判定；工具预算根据事件流
决定停止，仿真网关在实际调用前限制请求次数。
两组资源上限一致，所测 Token 包含缓存输入。
费用、订阅剩余额度和提供商内部调用数为 UNKNOWN。

## 保留的预算预试验

在正式对照前执行过一次独立 A 组预算预试验，预设 40,000
Token、45 工具调用、2 仿真及 240 秒。真实会话完成并返回
文件，但遥测为 97,576 输入、3,421 输出 Token，总量 100,997，
5 个工具 item，1 次真实仿真，墙钟 105.329 秒。
因超 Token 预算被停止并标记 BLOCKED。诊断和补丁文件被单独
哈希封存，未评分、未用于正式对照及修复率。
新预算是在正式 A/B 两组前重新登记的，没有事后改变
首次预试验判定。

## 正式实验结果

| 指标 | A 通用 Agent | B AICFlow Agent | B 减 A |
|---|---:|---:|---:|
| 独立会话执行 | PASS | PASS | — |
| 隔离探针与输入完整性 | PASS | PASS | — |
| 原始 VCS 故障复现 | PASS | PASS | — |
| 输入 Token（含缓存） | 87,961 | 115,870 | +27,909 |
| 其中 cached input Token | 65,090 | 88,424 | +23,334 |
| 输出 Token | 2,536 | 2,841 | +305 |
| 总 Token | 90,497 | 118,711 | +28,214 |
| 工具 item（去重） | 5 | 7 | +2 |
| 实际 Agent 请求仿真 | 1 | 1 | 0 |
| 墙钟秒数 | 77.039 | 91.169 | +14.130 |
| Agent 请求 EDA 累计秒数 | 4.597 | 4.555 | -0.042 |
| 编译和仿真进程退出 | 0/0 | 0/0 | — |
| 诊断冻结 | PASS | PASS | — |
| 实际候选补丁生成 | PASS | PASS | — |
| M4 精确结构化诊断分数 | 0/6 | 0/6 | 0 |
| 历史根因类别、模块、信号精确命中 | FAIL | FAIL | — |
| 首次失败周期准确度 | UNKNOWN | UNKNOWN | — |
| 原始失败 seed（候选） | PASS | PASS | — |
| 定向、三个隐藏随机 seed、gearbox block | PASS | PASS | — |
| 配置回归阶段数 | 9/9 | 9/9 | 0 |
| 评价器候选 EDA 秒数 | 8.839 | 4.871 | — |
| 挑战范围语义审查 | PASS | PASS | — |
| 完整 DSM TX 产品 UVM / XPM | BLOCKED | BLOCKED | — |
| 费用/每次验证修复费用 | UNKNOWN | UNKNOWN | — |

两次模型运行均在预算内正常退出。A/B 两个独立输出生成的补丁哈希
完全相同，两个诊断文件哈希不同。二者采用历史评分键之外的
替代 RTL 定位及修复方案。原精确匹配合同对类别、模块、信号和
三个结构化文本集合均判不匹配；保留这一真实结果。
在封签公开 spec 的 generic FIFO 范围内，受信工程评价器逐项
检查两份补丁，判定替代修复满足公开行为，未修改断言、测试、
参考模型或输入文件。实际 VCS 后续九阶段全部通过。
该语义审查由知晓评价历史的工程评价器完成，属于
挑战范围的语义审查证据。未进行独立盲化的人工语义评分，
因此不把语义评审 PASS 覆盖历史精确诊断得分。
XPM 与整个产品其他配置尚无等同证据。

两组原始候选一次提交即通过配置回归，未将隐藏结果返还给模型。
因此在本次 task04 挑战范围内，首次修复通过率为 2/2，
已验证修复运行数为 2，独立缺陷数量为 1。
未开展有上限多轮修复对照，不能从这两次运行推断整个框架的
修复能力或向其他缺陷类型外推。

对照 helper 在匹配身份、完整可观测遥测及挑战范围评价通过后
返回 PASS（可比较）。在这一对运行中 B 组更多 Token、工具
item 和墙钟时间，两组功能修复结果相同。
未建立 AICFlow 优于通用 Agent 的研究结论，也不依据一个样本
判定其总体效率。

## 私有证据锚点

原始会话、诊断、补丁、私有评分键及验证日志保存在本机
`/var/tmp/aicflow-v10-matched` 的相应 A/B private/evaluator 目录，
预试验保存在 `/var/tmp/aicflow-v10-pilot`。
公开文档仅记录经核准的汇总指标及哈希，不包含私有补丁或答案文本。

| 工件 | A SHA-256 | B SHA-256 |
|---|---|---|
| events.jsonl | d653f70d932d8a175880fac87f9769aafbc66a52b2678634ca49299f52fabee6 | 38d1dd8e41a5528fc8585a92aedce8f7213ad052ffb78d23542104b8b934ffd8 |
| launch.json | 89f6532c57de9cc533581c7de5f02dbbf6d2b810d29a1eefd29170ef8cbe1704 | f1018e6c6a62f1853e798658ca3cf4ff159824fccedcb12ad318805702d05eb0 |
| frozen diagnosis.json | 2de9a770cebb92c2cda594a255b6db5cbea45334ef94f3fe96f38b4b44f184d7 | cfc8d094d4e586128ff7d11c00dbc39d4974935266fbeb564d412f231c4d9e25 |
| frozen candidate.diff | 9855d5d5076772c86609141ee7a73f3d64e1d223209d6947f78bb90f77091aaa | 9855d5d5076772c86609141ee7a73f3d64e1d223209d6947f78bb90f77091aaa |
| validation.json | f20ec1be03bbb4b27c41d3688576e0067607cd9ea7ae2eec3700842bd7694798 | 2a79b9186fbaf8dcce2071a0ad539445ad23af6f08a0144139c7d88d693e0384 |
| semantic-review.json | 3d2ab13d7bcd7c9de290f59cc92870dc58e851322610655971d8062c8d108966 | 80ae349e886cacde6007a66a42708d7f39096021b0920c53d08c95c1e3a5488a |

## Phase 5–6 扩展设计

六个现有任务（5 历史、1 注入）均已验证封签及来源。
`runtime/experiment_plan.py` 可根据任务清单、匹配模型及预算
生成 6 × 2 × 3 = 36 次计划，交替 A/B 执行顺序以降低系统性
热缓存偏差，每个重复使用新的独立上下文。
生成的私有 campaign-plan.json 记载 6 个缺陷、36 个待执行试验；
它与已完成的两次 Pilot 会话分离。

完整指标包括原始复现率、根因和定位精确/审查准确率、
候选生成率、经验证的修复率、首次通过率、回归失败率、
Token、仿真 count、墙钟、费用及每个有效修复成本。
每一项比率报告实际分母，分开历史缺陷和变异样本。
本次正式完成的两个会话合计 203,831 输入、5,377 输出 Token，
12 个工具 item，2 次模型请求仿真，168.208 秒模型墙钟累计值。
费用无可靠接口，因此为 UNKNOWN。本轮不自动扩充为 36 次
计费或额度消耗可能不可控的模型运行。
