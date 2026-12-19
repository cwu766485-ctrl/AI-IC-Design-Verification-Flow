# Phase 17 修订实验预登记（PLAN ONLY）

本轮不运行真实模型。正式候选 R9/E4 Top-5 1/6、MRR 0.0946，原五项门槛中的两项未通过，状态为 **BLOCKED_OFFLINE_GATE**。所有阶段实际启动模型数为0，新 Token 额度批准与消耗均为0。

预登记代码 `5a42f49`，保持原模型 `gpt-6.2-sol`、medium reasoning，公开封签、独立回归和真实 usage 要求。每次会话仍有50工具、2次公开仿真、600秒的共同资格线。预算 Token 为 Input+Output 事后软资格线，保守预留基于 V1.0 的78次以及 Phase9 的4次已启动历史真实用量，失败和超预算均计入。

| 优先阶段 | 组别 | 任务数 | 单会话资格线 | 计划会话 | 首配对预留 | 全阶段历史保守预留 | 状态 |
|---|---|---:|---:|---:|---:|---:|---|
| CD | C/D | 3 | 500,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| AD | A/D | 3 | 500,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| BD | B/D | 3 | 500,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| budget100K | C/D | 3 | 100,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| budget250K | C/D | 3 | 250,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| budget1M | C/D | 3 | 1,000,000 | 6 | 2,174,946 | 9,485,384 | BLOCKED_OFFLINE_GATE |
| heldout | A/D | 9 | 500,000 | 18 | 5,769,070 | 51,921,630 | BLOCKED_OFFLINE_GATE |

C/D 阶段内部优先 Task03 → Task02 → Task06；之后才考虑 A/D、B/D、预算梯度与九项独立 held-out。表中为历史实际最坏用量预留求和，用于后续预算审批讨论，不能解读为本轮实际消耗、预测的模型消耗或已获得额度。本轮实际新增 Provider 输入、输出、缓存、工具调用、端到端耗时、验证修复率均 NOT_RUN / UNKNOWN。

历史真实 Phase9 的四次会话 5,100,106 Token、496/496 独立回归阶段通过、0 次预算内修复保持历史记录，不作为第三轮实测。

可信预登记文件 `/var/tmp/aicflow-v11-phase17-revised-plan.json`，SHA-256：`c52b5c71f920044b5201039a843a9d87a4e26827d4feb428eea8b801397796f2`。文件记录候选算法和证据模式、排名文件与实际候选排名 hash、开发任务派生配置 hash、分析代码 hash、独立原 R5 gate、原阈值和计划状态。当前 Phase16G 路径显式限制为 plan-only。

未来如固定方案达到五项正式门槛，另行申请和登记新实际预算，按上述配对顺序执行；九项 held-out 仍未用于开发或排序。不得以开发集最优方法替换预登记策略来绕过本轮门禁。

## 第四轮补充预登记

冻结候选 R10/E4-trace，配置、排名文件和代码哈希由第四轮 Phase16L 门禁核验。Top-5 1/6、MRR 0.0800，两项未过，原五项门槛不变。全部阶段维持 BLOCKED_OFFLINE_GATE；首个 Task03 C/D 历史保守预留仍为 2,174,946 Token，实际批准和新增消耗为 0。可信计划文件 `/var/tmp/aicflow-v11-phase17-fourth-round-plan.json`，SHA-256 `803e9a609ad4ee3c170d452480a291ff008813c47e5b59711e0cb6bd3c53bcc9`。

[第四轮门禁逐项验收](phase16H-L-report.md)。

## 第五轮补充

phase16Q 独立生成及评价封签通过版本绑定检查；R11/E1 数值门槛仍为3/5，所有对照阶段 BLOCKED_OFFLINE_GATE。首配对历史保守预留 2,174,946 Token，实际新模型会话0。计划文件 `/var/tmp/aicflow-v11-phase17-round5-plan.json` SHA-256 `1f8e012c7ce2a19e2a384c2b293b22226e886ab48c6bd727e2057cf26edd6c83`。
