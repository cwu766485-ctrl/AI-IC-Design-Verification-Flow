# V1.1 工程候选版本验收清单

## 最终工程收口 · 2026-12-20

工程候选标签 `v1.1.0-rc1`，工程基线 `f4d5d89`。完整状态见[分支收口记录](v1.1-closure-status.md)。

| 项目 | 判定 | 核验结果 |
|---|---|---|
| 工程迭代 | CLOSED | 冻结 R12/E5，保留原有分支及历史实验 |
| 离线验收 | PASS | 五项启动门槛及五项附加工程目标均通过 |
| 研究验收 | INCOMPLETE | Phase 17 与 Phase 18 仍受阻 |
| 冻结算法、原始首包和预检 | PASS | 三题原排名和九个 E5 回复 SHA-256 一致 |
| 工程测试 | PASS | 本地及远端各 451/451，零跳过 |
| 客户端交付 | PASS | 同等行次下打印字节减少 33.65%，真实 Token 收益未知 |
| Phase 17 正式配对 | BLOCKED | 两轮历史均早停，新协议没有实际会话 |
| Phase 18 定位研究目标 | FAIL | 全池召回 79.29%，目标 85% |
| Phase 18 整体验收及发布 | BLOCKED | 无完整合规对照及九题盲测，正式发布暂缓 |

[原始门槛、复核数据与实际局限](phase17-18-acceptance.md)

## 历史验收 · 第二次 C/D 配对 · 2026-12-20

| 范围 | 状态 | 依据 |
|---|---|---|
| R12/E5 冻结与回放 | PASS | 原门槛和工程指标保持，三题预检排名及九次 E5 查询一致 |
| 自动化和计量 | PASS | 374/374，通过原始 usage、首包、查询、提交与公开验证补丁摘要核对 |
| Task03 独立验证 | PASS | 两份补丁分别通过 124 个阶段及审查，D 预算合格，C 超预算 |
| Phase 17 扩展 | FAIL | [配对实际成本](phase17-efficiency-results.md)，C 超预算及 D 未缓存输入降幅不足，后四次 NOT_RUN |
| Phase 18 与发布 | DEFERRED | 只有一个开发缺陷，缺合规配对、跨工程和盲测证据 |

## 历史验收 · 第一次 C/D 配对 · 2026-12-20

| 范围 | 状态 | 核查内容 |
|---|---|---|
| Phase 16R | PASS | [正式门槛 5/5 与附加目标 5/5](phase16R-report.md)，原六题与原候选区间 |
| 实现与交付 | PASS | 296 项测试、18 次 CLI 完整响应比对、124 条采样引用重放通过 |
| Phase 17 实验一致性 | PASS | 三题 C/D 网关预检通过，实际 Task03 两组首包匹配，15 次网关请求与回复核验通过 |
| Task03 功能验证 | PASS | C、D 补丁分别执行并通过 124/124 独立 VCS 阶段。两次提交对应同一个缺陷 |
| Phase 17 配对扩展 | FAIL | [两次真实会话](phase17-cd-results.md)均超过 500,000 Token 资格线，总输入及未缓存输入降幅不足，端到端耗时增加。按登记早停 |
| Phase 18 及正式发布 | DEFERRED | 缺独立盲测、预算内修复与充分的成本对照 |

## 此前各轮原始验收

V1.1 继续使用 `aicflow-v1.1-hardware-aware-rtl-debug` 开发分支，
基线 `v1.0.0`（`cb47841d08ab9547e8778662a5e729685fef5d9e`）。
工程候选版本与正式发布标签采用独立判定。

| 阶段 | 验收范围 | 状态 |
|---|---|---|
| 0 | 177 项原回归、78 会话离线 usage/profile 重算 | VERIFIED |
| 1 | Task02 压缩、事件 ID 及源文本精确校验 | VERIFIED |
| 2 | 六个开发 DUT 实际配置 elaboration 与静态依赖、可信图缓存 | VERIFIED |
| 3 | 五项原故障匹配公开 VCD，多时钟、四态和无波形降级 | VERIFIED |
| 4 | 组合、时序寄存器、保持、选择、跨模块与有界切片 | VERIFIED |
| 5 | 可解释排序及独立开发集评分 | PARTIAL（定位研究指标尚未达到） |
| 6 | L0/L1/L2 增量预算、重复查询、精确引用、公开 fallback | VERIFIED（本地证据包预算） |
| 7 | 轻量工具、独立会话隔离、公开候选验证与冻结 | VERIFIED（接口及 EDA 演练） |
| 8 | 15 项封签，9 个新增 held-out 原故障与固定参考回归 | VERIFIED |
| 9 | E0/E1 完成、4 次 A/D、496/496 独立回归阶段 | PARTIAL（0 次预算内验证修复，B/C 未运行） |
| 10 | 冻结基线及逐任务跨阶段覆盖审计 | VERIFIED |
| 11 | 多起点、事务和层次化选择 | VERIFIED（离线召回提高） |
| 12 | 动态控制、FSM、内存 RAW、波形投影 | VERIFIED（合同及离线测试） |
| 13 | R0–R5 固定排序与解释特征 | PARTIAL（Top-5/MRR 未过门槛） |
| 14 | 预算、增量证据、引用去重及结构化状态 | VERIFIED（本地工程效果） |
| 15 | 批量高层查询、分页与可信图缓存 | VERIFIED（离线工具协议） |
| 16 | 六任务两轮消融及固定排名上下文复测 | VERIFIED（实验完成；门槛 FAIL） |
| 16A | 原始候选分数、特征、同分与证据损失审计 | VERIFIED |
| 16B | 固定候选池重排序对照 | VERIFIED |
| 16C | R6 特异性与 R7 公开异常 | PARTIAL（R6 负面、R7 无正异常记录） |
| 16D | R8 融合、R9 层次 | PARTIAL（R8 改善，R9 总体低于 R8） |
| 16E | E0–E4 同预算、精确引用及重复审计 | PARTIAL（初始证据召回低） |
| 16F | 六任务排序/证据消融、LOTO/LODO、合成合同 | VERIFIED |
| 16G | 候选 R9/E4、214 项全量测试、五项原门槛 | VERIFIED（离线实验）；FAIL（2/5门槛未过） |
| 17 | 真实实验预登记，PLAN ONLY | BLOCKED_OFFLINE_GATE（新模型实验 NOT_RUN） |

测试、离线定位与基准资格细节见 [Phase 0–2](phase0-2-report.md)、
[Phase 3–8](phase3-8-report.md) 以及 [Phase 9](experiment-results.md)。
所有真实模型会话必须有独立 session 证据、隔离 receipt、封签输入 hash 和
真实 usage，预算外真实消耗单独保留。修复成功须有实际候选补丁、完整回归及
可信语义审查，按共同的预算规则判断资格。

Phase 9 的 189/189 测试和 4/4 历史候选完整独立回归仍为历史证据，且全部超预算。
第二轮全量自动化测试 **199/199 PASS**，相关 RTL 召回提高到 79.29%，Top-5 为 0/6、MRR 为 0.0398。
真实模型实验门禁未通过，本轮没有增加模型消耗。完整结果见
[Phase 10–17](phase10-17-report.md)。

此仓库内容为公开框架及脱敏工程报告，私有 RTL、历史修复、答案、原始日志、
候选代码和认证材料保存于可信评价环境。最终版本仍为工程候选版本。

第三轮最终固定 R9/E4 相关 RTL Recall 79.29%，Top-5 1/6、MRR 0.0946，
初始包命中 1/6、相关 RTL 召回4.17%，214/214 全量测试通过。
原 R5 门槛独立保留，新候选正式门槛失败；实际新增模型用量0。
详见 [V1.1 第三轮收口](v1.1-closure-status.md) 与 [16G](phase16G-offline-closure.md)。

## 第四轮 16H–16L

| Phase | 工作 | 状态 |
|---|---|---|
| 16H | 基线复现、异常特征传播及事件时间归属 | VERIFIED |
| 16I | 契约投影、可观测状态及真实检查 | VERIFIED（真实确认异常证据不足） |
| 16J | Checker、事务分析、局部 MUX 反事实、R10 | IMPLEMENTED；真实反事实 UNKNOWN |
| 16K | 固定候选池 R0–R10、E0–E4 与 E4-trace、LOTO/LODO | VERIFIED（部分指标退化） |
| 16L | 226 项测试、冻结配置、离线数值门禁 | 3/5 PASS，BLOCKED_OFFLINE_GATE |
| 17 | 修订预登记及历史成本预留 | PLAN ONLY |
| 18 | 最终研究验收 | DEFERRED |

[完整第四轮实验结果](phase16H-L-report.md)。

## 第五轮

| Phase | 状态 |
|---|---|
| 16M | VERIFIED：六题旧排名和历史 query 完整一致 |
| 16N | VERIFIED：四态数值、事务身份、归属与隔离回归 |
| 16O | PARTIAL：局部与握手窗口合成正例通过，真实观测不足；复杂事务绑定待验证 |
| 16P | VERIFIED：固定池 R11/E1 完全回退 single-temporal |
| 16Q | VERIFIED：六题一次冻结评价，原五项门槛3/5通过 |
| 17 | BLOCKED_OFFLINE_GATE |
| 18 | DEFERRED |

[第五轮实际评价与停止条件](phase16M-Q-report.md)。
