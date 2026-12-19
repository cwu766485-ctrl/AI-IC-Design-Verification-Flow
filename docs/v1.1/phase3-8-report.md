# AICFlow V1.1 Phase 3–8

在 `aicflow-v1.1-hardware-aware-rtl-debug` 的 Phase 0–2 基础上，
实现从真实波形、静态依赖、跨周期切片、可疑位置排序到增量证据包、
单 Agent 工具入口和独立 held-out benchmark 的完整离线通路。
所有验证使用 Python、已封签 RTL、VCS 以及已登记的历史缺陷。
未启动实际模型会话。

## Phase 3 — Waveform Intelligence

`runtime/waveform` 固定 `pyvcd==0.5.2`，流式解析 VCD，统一使用整数
fs 时间轴，保留四态向量、位选、数组元素、层次 scope、alias 及原始
VCD SHA-256。索引支持按信号和时间窗口投影，保存窗口开始前的最后
可见值。ClockMapper 按各自观察到的有效边沿分别计算相对周期。
边沿前采样用于握手与非阻塞更新的输入，settled 值用于输出和
寄存器变化。VCD 无法恢复完整 SV delta-region 次序，未知及多重触发
保守处理。

显式接口契约支持 valid/ready 握手、stall、payload/valid 稳定性检查、
复位和恢复、寄存器/FSM transition、固定流水线延迟及 FIFO push/pop
与 full/empty 检查。通过/失败波形差异仅允许使用已登记的公开通过
运行，按独立时钟域的观察边沿对齐。

实际 VCS 公开失败波形重新采集五项，保持原 RTL、测试逻辑、seed 和
checker，只在独立 testbench 副本添加 VCD dump。每项原始首故障与
再次运行的时间、tag 和消息完全一致。Task02 使用原始失败日志和
RTL 静态分析作为无波形降级用例。每份波形均绑定原始 hash 和
仪器化 testbench hash，未修改 V1.0 原封签。

| 任务 | VCD 字节 | 失败时刻 ns | 实际观察时钟域 |
|---|---:|---:|---|
| Task01 | 36,604,500 | 395 | aclk |
| Task02 | — | 53,670,035 | 无波形 |
| Task03 | 40,432,840 | 110,415 | aclk |
| Task04 | 7,170 | 28 | s_axis_aclk / core_clk |
| Task05 | 2,556 | 77 | wr_clk / rd_clk |
| Task06 | 354,421 | 22,575 | clock |

波形可观测异常与实际内部故障周期各自保存。缺少可证明的内部故障
信息时，内部故障周期为 UNKNOWN/空值。FIFO、协议和流水线检查只在
声明的接口契约下执行。

## Phase 4 — Temporal Backward Slicing

`runtime/localization/temporal_slice.py` 使用
(signal, bit_range, time_fs, before, domain) 表示回溯节点。
组合边保持同一采样时刻，非阻塞寄存器追踪最近有效触发边沿的输入，
写条件使用有限的四态逻辑求值，所有候选写均明确不活跃时回溯寄存器
保持行为。支持层次端口、向量拼接的目标位映射、普通 case 选择和
条件分支、独立时钟及保守的异步事件处理。

三个流水级的回溯合同测试已验证输出在第100周期时继续追踪到
stage2@99、stage1@98、input@97。缺失波形、未观测控制、跨域、未知
函数副作用、动态 memory 地址和多潜在驱动保留不确定关系。
搜索具有明确的节点、边与深度上限，输出截断状态、对应源位置、
跨周期或静态连线原因及观察值。

## Phase 5 — Suspicious RTL Ranking

`runtime/localization/suspicious_rtl.py` 按方案的初始权重
D=0.25、T=0.25、A=0.20、F=0.15、P=0.15 归一化并排序。
D 由结构距离与边类型计算，T 由观察到的时序关系计算，A 为公开失败
信号关联，F 为已对齐的公开通过/失败行为差异，P 为协议违规证据。
本轮开发集没有登记可直接配对的公开 passing VCD，F 分量为零。
公共日志中的 engine 索引通过 elaborated 拼接位映射到实际引擎，
未用 held-out 参考补丁、根因信号或答案选择 seed。

开发集六项的真实定位验收以原私有已知修复 RTL 与失败 RTL 的
diff 行范围作为独立标注，排序结果先冻结，再读取标注评分。
消融包括 D-only 与无波形静态切片。Top-k 命中指前 k 个排序 RTL
位置中至少一个覆盖独立标注的故障行。Relevant RTL Recall 为
被全部排序位置覆盖的标注区间比例，Search Space Reduction 使用
唯一排序 RTL 行数相对于 DUT RTL 总行数。

## Phase 6 — Budget-Aware Context Selection

`runtime/evidence/context_budget.py` 使用确定性贪心近似。
按边际信息价值除以成本排序，采用 Jaccard 相似度冗余惩罚，
强制保留每个不同失败签名的首次摘要与规格首块。其余规格、排序
RTL 片段、依赖关系和波形协议事件按预算加载。L0/L1/L2 单次
增量上限为 2K/8K/16K。预算使用紧凑 JSON 全包 UTF-8 字节数作为
保守本地 Token 估计，provider usage 继续由 Phase 0 真实统计。
原始文本与完整图保持本地，返回 ID 和增量内容。

`get_failure_event` 可以把首次摘要展开成精确原文。内容哈希去重
保留这种由摘要到原文的增量扩展能力。重复请求同一原文返回空增量。
累计证据估计与独立会话预算关联，超限时返回明确状态。

## Phase 7 — Lightweight Agent Runtime

`runtime.hardware_debug.HardwareDebug` 在可信侧建立日志证据库、
pyslang 图、波形索引和排序。Agent 侧仅得到公开封签 packet 和
轻量请求脚本，在独立 B 组 workspace 内执行：

```bash
./aicflow analyze
./aicflow evidence '{"level":"L1"}'
./aicflow expand '{"method":"get_failure_event","args":{"event_id":"EVT_000001"}}'
./aicflow expand '{"method":"get_rtl_span","args":{"path":"source/rtl/example.sv","start_line":10,"end_line":20}}'
./aicflow validate
./aicflow submit '{"status":"PATCH_SUBMITTED"}'
```

可按需调用 expand_signal_dependency、get_driver_cone、
get_waveform_window、get_register_history 和 get_protocol_context。
可信网关接受固定 JSON 方法，检查公开 packet seal，执行原 seed
候选验证，返回公开结果及有限失败反馈。每个查询保留可信侧 request、
reply hash、响应记录和本地成本。Patch 必须能实际 apply 并通过既有
RTL-only 修改完整性检查。Hidden regression 仍由原 evaluator
在冻结后独立执行。

模型返回已交付的 Evidence ID，可信端自动从冻结日志/源码以及
VCD 采样值的原始变更行生成 V1 格式引用，保留模型提交原件和
标准化诊断。终止状态为 PATCH_SUBMITTED、NO_VALID_PATCH、
INSUFFICIENT_EVIDENCE、BUDGET_EXCEEDED 或 TOOL_FAILURE。
提交状态必须与实际 patch artifact 绑定。

实际使用 Task04 进行了轻量客户端请求、增量 ID 展开、重复查询、
真实 VCS 公开候选验证与可信提交的端到端演练。
演练使用评价器提供的已知修复作为测试 fixture，公开候选验证 PASS，
标准化引用与原文一致，重复提交被拒绝。此次演练不计入模型修复率。

已有 V1 A/B runtime 保持兼容。对于登记了 hardware_config_sha256 的
任务目录，`runtime.campaign` 会为 B 组启用 V1.1 轻量 gateway。
本机可信端也可批量运行高层证据请求：

```bash
./aicflow analyze <public-packet> <analysis-config.json> --output <compact-replies.json>
# 可通过 --requests 指定预先准备的 JSON 请求数组。
```

## Phase 8 — Benchmark 扩展

冻结原六项为开发集。新增九项均属于已核实的实际历史问题，
独立提交与父提交、历史 diff hash、重建源 SHA-256、原始失败签名、
固定参考版本及独立验证计划均保存于可信评价器。对历史重建样本
明确记录实际代码来源与复现方式。新任务没有参与排序权重、
seed 选择或预算算法调参，关联的缺陷族保持在同一 split。

| 项目 | 原开发集 | 新 held-out | 合计 |
|---|---:|---:|---:|
| NMAForge | 3 | 3 | 6 |
| DSM TX | 2 | 3 | 5 |
| NutShell | 1 | 3 | 4 |
| **合计** | **6** | **9** | **15** |

九项原始公开失败均由真实 VCS 重新复现，并建立中性 packet /
SHA-256 seal。在修正版本上执行 original、directed、hidden stimulus
和 mandatory 回归，实际 53/53 配置阶段通过。新增任务另按真实
公开 DUT 参数执行 pyslang elaboration，9/9 零错误。短日志与
波形的结构提取等代码均保持与之前开发集相同，held-out 根因答案
仅由可信 evaluator 保存。

部分新增用例基于历史修复提交的父版本与固定版本；另有 NMAForge
单缺陷历史重建与 DSM 控制面历史谓词/事务取消重建，均核验历史 diff
及实际前后行为。使用相同合法 testbench 比较两个版本，不将新注入
的假设变异称为历史缺陷。原开发集仍包含一项既有 mutation，最终
15 个独立任务为 14 个历史缺陷及 1 个已知 mutation。
同类机制共享历史基座或测试 harness 的任务均属 held-out。

资格初试中发现两项私有 stimulus variant 的预期计数/地址与新
刺激不一致。保留失败的资格收据，修正对应私有测试的刺激预期，
重新完整执行资格验证并获得 PASS。原公开失败日志、检查和封签
源未被削弱。九项的最终资格收据经日志、配置及 source hash
重新核验后生成最终目录。

本机可信目录（不加入 Git）：
- /var/tmp/aicflow-v11-phase8/ready/catalog.json：15 项 V1.1 实验目录，
  包含分析配置及其 hash，五个开发任务附有匹配真实波形。
- /var/tmp/aicflow-v11-phase8/ready/answer-keys：私有评分键。
- /var/tmp/aicflow-v11-phase8/ready/historical-provenance.json：完整历史提交、
  父提交和 diff 哈希。
- /var/tmp/aicflow-v11-phase8/benchmark-closed/catalog.json：原九项扩展收据目录。
- /var/tmp/aicflow-v11-dev-waves：五项真实公开波形重复采集收据。
- /var/tmp/aicflow-v11-dev-validation-final/gateway/receipt.json：实际 VCS 网关演练。

开发集独立评估入口：

```bash
python -m runtime.v11_development --catalog <ready-catalog.json> \
  --annotations <development-annotations.json> --output <new-private-output>
```

基准资格入口（可复用已经验真且源/配置/阶段收据完全匹配的资格目录）：

```bash
python -m runtime.benchmark_expansion --development <development-catalog.json> \
  --entries <private-curated-entries.json> --output <new-private-output> \
  --qualified-root <prior-verified-qualification-root> --jobs 3
```

Phase 8 完成后，后续真实独立 A/B 运行可使用
`runtime.experiment_plan`、`runtime.campaign` 与既有
`runtime.evaluate_campaign` 入口，对开发集与 held-out 源分别评分。

## 最终量化结果（2026-12-19）

当前完整排序的开发集数据（六项，held-out 评价次数 0）：

| 方法 | Top-1 | Top-3 | Top-5 | MRR | Relevant RTL Recall | 平均搜索空间缩减 |
|---|---:|---:|---:|---:|---:|---:|
| 固定五特征权重 | 0/6 | 1/6 | 1/6 | 0.1148 | 34.64% | 92.30% |
| 仅结构距离 D | 1/6 | 1/6 | 1/6 | 0.2078 | 34.64% | 92.30% |
| 无波形静态切片 | 1/6 | 1/6 | 1/6 | 0.2078 | 34.64% | 91.74% |

序列化图仍在可信侧；六项排序位置包含 1,376 个唯一 RTL 行
（按任务统计），原 DUT RTL 共 35,879 行，按行数加权的搜索空间
缩减为 96.16%。首版五特征排序的 Top-5 命中率为 16.67%，
MRR 低于结构消融。排序算法、指标计算及验证通路已实现，
定位效果仍需进一步改善才能达到高准确率研究目标。
保留方案的预登记初始权重并完整记录消融结果。

| 任务 | 排序位置数 | 独立标注召回 | L0 估计 | L1 增量估计 | L2 增量估计 |
|---|---:|---:|---:|---:|---:|
| Task01 | 112 | 20.00% | 1,953 | 7,798 | 8,827 |
| Task02 | 295 | 0.00% | 1,507 | 7,904 | 10,834 |
| Task03 | 143 | 42.86% | 1,832 | 7,569 | 3,732 |
| Task04 | 77 | 25.00% | 1,862 | 7,854 | 4,376 |
| Task05 | 14 | 100.00% | 1,641 | 2,796 | 1,536 |
| Task06 | 544 | 20.00% | 1,944 | 7,759 | 15,846 |
| **合计** | **1,185** | — | **10,739** | **41,680** | **45,151** |

六项原 DUT RTL 与原始日志合计 3,283,441 字节。L0+L1 初次证据
内容合计 52,419 字节，较直接读取全部上述原文减少 98.40%。
加上 L2 增量后合计 97,570 字节，减少 97.03%。
所有层级均满足配置的本地估计上限。该比较衡量确定性证据包大小，
真实模型输入、缓存与输出 Token、端到端修复率、真实会话时长
需由之后的匹配独立模型实验测得。

| 工程验收项 | 结果 |
|---|---:|
| 全套 Python 自动化测试 | 184/184 |
| 五项真实波形重放的首故障一致性 | 5/5 |
| 无波形降级 | PASS |
| 组合、三流水级、保持、跨模块、位选与四态合同 | PASS |
| L0/L1/L2 证据预算、精确引用与增量查询 | 6/6 |
| 轻量 gateway 真实公开 VCS 候选验证及提交演练 | PASS |
| 原 6 + 新 9 个独立任务封签 | 15/15 |
| 新 9 项历史原始故障复现 | 9/9 |
| 新 9 项固定参考回归 | 53/53 阶段 |
| 新 9 项实际 RTL 参数 elaboration | 9/9，零错误 |

最终开发评估：
/var/tmp/aicflow-v11-phase8/development-selected-final/summary.json。
历史提交独立复核：
/var/tmp/aicflow-v11-phase8/history-audit/summary.json。
最终网关演练：
/var/tmp/aicflow-v11-phase8/gateway-final/receipt.json。
