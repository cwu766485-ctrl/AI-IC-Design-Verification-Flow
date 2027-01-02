# AICFlow 研究介绍

## 中文 30 秒

AICFlow 用于数字 RTL 的验证引导修复。它把公开规格、仿真首个失配和 RTL 依赖送入修复回路，先用语义 Checker 和公共测试筛选，再把封存补丁交给隔离评估。同步 FIFO 工程样例自动生成 18 项义务。十个开发变体的同义务计划比较将采样周期从 670 降到 460。当前证据来自开发集。

## 中文 3 分钟

我关注的是如何用验证结果约束 RTL 修复。系统先用 pyslang 展开设计，确认端口和存储绑定，然后按显式契约生成测试。一次公共仿真失败后，提取最早失配的周期与信号，结合依赖切片交给 Astra 规划与 Sol 执行。候选须通过编译、公共测试及适用 Checker，随后按哈希封存并送独立评估。生成阶段不接收隐藏评分。

成功案例是深度 3 FIFO 的读指针提前回卷。公开台架第 6 周期发现预期值为 2 而观测为 0。Sol 用 14,135 token 修正边界，经 Icarus 和 VCS 独立台架验收。失败案例是历史 Ibex #907 有补丁通过公开探测，官方评分却失败，说明测试覆盖和 Checker 仍有漏放。在本轮已见 FIFO 四臂对照中，原生 Codex 与 AICFlow 选中同一补丁，完整组成本更高。这个结果划清了实现功能与总体收益之间的证据边界。

对性能我分别计量采样周期、编译、仿真和完整墙钟。一个十变体 FIFO 开发集上，紧凑计划保持判定一致并减少 31.3% 采样周期。本轮 Icarus 三次复核的端到端中位数只少约 6.6%，纯仿真中位数没有加快。当前版本定位为可复现工程 RC，后续用严格隔离的未见项目检验总体收益。

## English 90 seconds

AICFlow is a verification-guided repair workflow for digital hardware RTL. It elaborates a design, checks its interface against an explicit contract, generates public FIFO tests, and feeds the first observable mismatch and relevant RTL dependencies into a budgeted repair loop. Candidate RTL must pass the public test and applicable semantic checks before it is frozen. A separate evaluator scores the exact frozen artifact.

In one depth-three FIFO development case, public simulation caught early read-pointer wrap at cycle six. A single Sol call produced a correction using 14,135 tokens, and Icarus and VCS independently accepted the frozen candidate. On ten synthetic development variants, a compact plan preserved all verdicts while reducing sampled cycles from 670 to 460. That reduction should be reported separately from wall-clock performance. Three fresh Icarus measurements showed a smaller and variable wall-clock effect. In a separate seen-case pilot, native Codex and the full workflow chose the same repair. The full workflow used more tokens on that case. We retained the negative results and froze reproducible engineering artifacts. A project-disjoint evaluation remains necessary for any general repair-performance claim.

## English résumé bullet

Built and evaluated a verification-guided RTL repair pipeline with 18 generated FIFO obligations, frozen independent scoring and 548 passing repository tests. Reduced sampled cycles from 670 to 460 with unchanged verdicts on 10 synthetic FIFO variants, and verified a model-generated repair using Icarus and VCS.

## 个人贡献与 AI 边界

面试时以本人实际完成的规格、架构取舍、实验设计、验证和结果核查为准。项目回执明确记录 Astra 的规划与 Sol 的代码执行和候选生成。可以用已归档的基线、模型计量、公开检查及独立评分说明协作分工。个人贡献的描述需与真实提交和实验记录一致。
