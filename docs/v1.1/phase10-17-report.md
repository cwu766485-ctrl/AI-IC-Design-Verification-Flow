# AICFlow V1.1 第二轮工程优化报告（Phase 10–17）

日期 2026-12-19。开发分支 `aicflow-v1.1-hardware-aware-rtl-debug`。
V1.0 基线为 `cb47841`，第二轮冻结基线为 `3dae2f8`。
首轮排序实现 `d012ace`，最终固定排序实现 `c544fb5`，工程门禁与上下文收口代码 `a921b6f`。本轮使用原六个开发任务的
封签 RTL、实际配置及五份与故障匹配的 VCD，Task02 无 VCD，采用静态降级。
九项独立 held-out 任务保持冻结且未参与此次开发集评分。

**工程优化已实现，Phase 16 离线评估实际完成。Phase 17 的真实模型实验
未达到启动门槛，本轮实际新增模型会话与新消耗均为零。**

## 开发与验收状态

| Phase | 实现位置及实际工作 | 状态 |
|---|---|---|
| 10 | `runtime/phase10_audit.py` 六任务图、切片、排名、证据包及实际工具输出代理逐层审计 | VERIFIED |
| 11 | `runtime/localization/fault_seeds.py` 多起点、事务、断言引用、超时、协议、层次别名和静态降级 | VERIFIED（开发集覆盖） |
| 12 | `runtime/localization/temporal_slice.py`、`signal_dependency.py`、`protocol_checker.py` 动态 guard、定址内存、保持/FSM/回压、FIFO 跟踪与跨时钟保守处理 | VERIFIED（合同测试及真实离线任务）；未解析条件和 CDC 保留未知 |
| 13 | `runtime/localization/suspicious_rtl.py` R0–R5 可切换，固定权重和多起点支持 | PARTIAL（排序准确率门槛未达到） |
| 14 | `runtime/evidence/`、`hardware_debug.py` 精确引用去重、增量证据、排名头部预留、成本估计、结构化状态与批量预算 | VERIFIED（本地预算、重复 ID）；真实 Token 效果 UNKNOWN |
| 15 | `runtime/hardware_client.py`、`hardware_gateway.py`、`hardware_session.py` 高层 investigate/batch/state、分页候选、可信图缓存 | VERIFIED（离线调用协议）；真实模型工具数效果 UNKNOWN |
| 16 | `runtime/phase16.py`、`phase16_context.py` 两轮固定排序消融和独立上下文重放 | VERIFIED（实验完成），门槛 FAIL |
| 17 | `runtime/phase17.py` C/D → A/D → B/D → 预算梯度 → held-out 计划和可执行门禁 | BLOCKED（Top-5、MRR 不达标，真实会话 NOT_RUN） |

Phase 10 的详细标注覆盖损失见 [逐层审计与预登记设计](phase10-17-design.md)。

## Phase 11–13 算法实现

从公开失败事件的显式信号、可辨识层次名、最近匹配的启动事务、实际端口生产者
和协议异常生成候选起点。优先区分完成、状态进展、握手、数据和控制角色，使用
稳定排序与角色/层次多样性轮选，最多 24 个起点。对非唯一层次匹配保持未知。
自动投影最多额外 96 个公开信号，从日志起点以及两层邻域控制和时钟依赖得到。
已有 VCD 投影与新增信号在同一次扫描中构建索引，保留原合同必需信号以及 X/Z。

时序切片以 `(signal, select, time_fs, sample_phase, clock_domain)` 为节点，
每起点限制 20 层、1,200 节点、6,000 边。已观察 guard 判定 inactive 的组合
数据路径可以剪枝，控制依赖仍保留。寄存器追踪实际采样边沿，保持分支沿原值
回溯。内存地址若能从常量或已观察索引求值，就追踪对应元素的写入与保持；
竞争写入、地址未知或 CDC 不确定关系保守处理。新增精确 guard 表达式和声明
位置，切片达到遍历上限时也保留已到达驱动位置。FSM 记录已知最近状态迁移；
有显式契约时可以计算握手、回压、FIFO 接受净占用、对齐通过/失败波形首次差异。
真实内部根因时刻在无独立参照时仍可能未知。

R3–R5 固定加权使用以下分量：

- `distance = 1/(1+depth)`；静态恢复位置衰减。
- `execution` 为观察到且可解释的活跃写入/保持占路径边数的比例。
- `confidence` 为可确认依赖边比例，缺失波形样本时不产生正动态证据。
- `temporal` 为已观察时序关系；协议/差异异常起点进一步按路径时间距离衰减。
- `control` 识别可观察控制、使能、复位与保持路径；不确定时降低动态分量。
- `support` 为独立起点占比与不同证据角色占比的平均，`seed` 为公开证据强度。

| 模式 | 距离 | 执行 | 可信度 | 时序 | 控制 | 多起点 | 起点强度 |
|---|---:|---:|---:|---:|---:|---:|---:|
| R3 | .30 | .25 | .20 | .15 | .10 | — | — |
| R4 | .25 | .20 | .15 | .10 | .10 | .15 | .05 |
| R5 | .20 | .20 | .15 | .10 | .10 | .15 | .10 |
| R5 无波形 | .35 | — | — | — | .20 | .25 | .20 |

无波形 R5 依据静态距离、控制、不同起点支持与公开事务强度；R4/R5 保留静态恢复。
声明位置与纯静态恢复路径经过固定衰减。两次实现保持上述权重。无训练模型，
无任务编号特殊规则，原 R0/R1/R2 真实数据保留，运行时模式可使用相同算法公式
在新版图上切换。旧图的精确复现使用冻结 commit。

## Phase 16 实际离线消融

下表是最终固定排序版本（`c544fb5`）的真实开发集宏平均。R0–R2 为冻结的 Phase 9
原始结果；R3–R5 在同一新版图和公开输入上生成。所有相关标注均在完整排名
输出落盘后才载入。首轮 R5 回召 79.29%、MRR 0.0207、Top-5 0/6；第二次
补齐投影/FSM/异常距离之后 MRR 0.0398、回召 79.29%、Top-5 0/6。

| 方法 | Top-1 | Top-3 | Top-5 | MRR | 相关 RTL 召回 | 搜索空间缩减 |
|---|---:|---:|---:|---:|---:|---:|
| R0 关键词 | 0/6 | 0/6 | 0/6 | 0.0149 | 6.67% | 97.09% |
| R1 原静态依赖 | 1/6 | 1/6 | 1/6 | 0.2078 | 34.64% | 91.74% |
| R2 原五特征 | 0/6 | 1/6 | 1/6 | 0.1148 | 34.64% | 92.30% |
| R3 动态时序 | 0/6 | 0/6 | 0/6 | 0.0319 | 79.29% | 74.60% |
| R4 多起点因果 | 0/6 | 0/6 | 0/6 | 0.0401 | 79.29% | 73.96% |
| R5 自适应证据 | 0/6 | 0/6 | 0/6 | 0.0398 | 79.29% | 73.96% |
| AST Only（新版，固定日志起点） | 0/6 | 0/6 | 0/6 | 0.0157 | 79.29% | 74.25% |
| AST + 波形活动 | 0/6 | 1/6 | 1/6 | 0.0716 | 79.29% | 74.25% |
| AST + 时序切片 | 0/6 | 0/6 | 0/6 | 0.0157 | 79.29% | 74.67% |
| Single-Seed R5 | 0/6 | 1/6 | 2/6 | 0.1485 | 42.74% | 91.44% |
| Multi-Seed R5 | 0/6 | 0/6 | 0/6 | 0.0398 | 79.29% | 73.96% |
| Dynamic Control Off | 0/6 | 0/6 | 1/6 | 0.0573 | 79.29% | 74.35% |
| Dynamic Control On | 0/6 | 0/6 | 0/6 | 0.0398 | 79.29% | 73.96% |

AST 三组使用同一纯公开日志起点；波形基线使用活动量；时序使用实际边沿与结构
排序。Single/Multi 使用相同每起点上限，多起点自然增加总搜索计算量。
Dynamic Control 两组保持同样起点及静态恢复候选。多起点提高召回 36.55 个百分
点，排序精度下降；动态控制开启没有带来排序收益。引入更广候选时，距离和
支持率评分仍偏向大量邻近控制位置，目前尚不能有效消除候选淹没现象。

| 任务 | 原 R2 排名 | 新 R5 排名 | 新 R5 召回 | 新图标注覆盖 | 额外已投影信号 / FSM 观察 |
|---|---:|---:|---:|---:|---:|
| Task01 | 16 | 9 | 40.00% | 100% | 26 / 1 |
| Task02 | 未命中 | 324 | 100% | 100% | 0 / 0 |
| Task03 | 43 | 40 | 85.71% | 85.71% | 65 / 1 |
| Task04 | 2 | 26 | 50.00% | 50% | 17 / 0 |
| Task05 | 10 | 17 | 100% | 100% | 0 / 0 |
| Task06 | 320 | 435 | 100% | 100% | 3 / 1 |

新版图覆盖含实际 guard 及信号声明位置，平均 89.29%。Task02 是主要覆盖恢复
案例，原始切片漏失变为可进入候选集，排名 324 仍然很低。Task04 的多起点排名下降，单起点模式仍保持原第 2 名；Task06 跨模块候选扩展后排名变差。
`--seed-limit 1` 已在实际 Task04 封签任务上复现与冻结 Single-Seed 排名逐项一致，
可在需要窄范围诊断时使用。`--no-dynamic-control` 提供动态控制消融切换。

### Context Budget 与 Candidate Limit Sweep

| 单次本地预算 | 原选择器的平均标注召回 | 预留前五排序片段后的召回 | 原 / 新返回 RTL 项数（六任务合计） |
|---:|---:|---:|---:|
| 2,000 | 0% | 0% | 2 / 2 |
| 8,000 | 0% | 0% | 39 / 48 |
| 16,000 | 7.50% | 7.50% | 84 / 83 |

| 候选数限制 | 排名列表标注召回 | 16K 证据包标注召回（预留前的固定实验） |
|---:|---:|---:|
| 30 | 24.17% | 7.50% |
| 100 | 31.31% | 7.50% |
| 200 | 35.48% | 7.50% |
| 500 | 61.19% | 7.50% |
| 全部 | 79.29% | 未运行全量包 |

初始 investigate 包的六任务相关 RTL 标注召回仍为 0%。新增前五片段预算
预留让模型可得到更多高排名 RTL，但由于定位准确率不足，没有提升相关区域召回。
这表明现阶段瓶颈已从覆盖缺失转移到候选优先级与初始证据选择。分页查询
`get_ranked_suspects(offset, limit)` 可以访问初始候选 200 以后的区域，
四个较大任务实际返回合计 74 项新的源证据（21、15、17、21）。

本地单次预算为完整 JSON UTF-8 字节保守估计，与 Provider 实际累计 Token 分开。
Task02 原日志 1,398,854 → 7,908 字节，压缩 **99.43%**。原始日志和精确引用机制保留。
最终排序扫参检查 1,249 次原文引用，固定排名上下文重放另检查 957 次，均无失败。
这是多次可复现引用校验次数，不能解读为独立故障样本数或真实模型引用次数。

## Phase 14–15 真实本地工程收益

在同一固定 R5 排名上分别执行 analyze + L1 evidence 和合并 investigate：

- 六个任务均返回相同 Evidence ID 集。调用由 12 次减为 6 次，减少 50%；
  完整工具响应由 59,287 字节变为 59,467 字节，增加 180 字节（批量包装）。
- 第二次相同 investigate 请求返回剩余新增证据，之前已返回的 Evidence ID 重复
  数为零。精确源范围已被完整覆盖时无需再次传输。异常中止的 batch 回滚已发送状态。
- `state` 保留已确认引用、公开失败、最后公开验证、查询数及本地估算消耗；
  `estimate` 返回本地查询上限，Provider 未报告 usage 的字段保留 UNKNOWN。
  这属于可信端结构化状态和增量检索，底层模型 Provider 历史上下文未被直接压缩。
- Task03 可信图缓存冷构建 26.439 s，命中 1.586 s（减少 94.00%）；
  4,302 节点、79,693 边、elaboration 错误 0，实际 R5 列表逐项一致。
  这是单机图构建时段观测，完整 Agent 端到端耗时仍需要真实实验。

FIFO 占用、定址内存 RAW、组合 guard、重复查询、预算事务回滚、模式隔离、
排序确定性和真实模型启动预算门禁均有新增针对性自动化测试。全量测试 **199/199 PASS**，
新增 10 项针对性回归。

## Phase 17 注册与门禁

| 离线指标 | 最低启动门槛 | R5 结果 | 门禁 |
|---|---:|---:|---|
| Top-5 | ≥4/6 | 0/6 | FAIL |
| MRR | ≥0.40 | 0.0398 | FAIL |
| 相关 RTL 召回 | ≥70% | 79.29% | PASS |
| Task02 日志压缩 | ≥95% | 99.43% | PASS |
| 精确引用失败 | 0 | 0 | PASS |

预登记 C/D 先行，之后 A/D、B/D、100K/250K/1M 预算梯度及 9 个 held-out
A/D 配对。真实模型接口沿用 `gpt-6.2-sol`、medium、相同封签输入、50 工具、
2 公开仿真、600s 和独立候选回归规则。使用 V1.0 的 78 次与 Phase 9 的 4 次历史
真实消耗共同更新保守预留，Task03 首个 C/D 配对需 2,174,946 实际 Token 预留。
新模型预算需要单独登记与批准，Phase 17 启动程序已实测拒绝离线门槛失败，本轮无
任何新真实模型调用，所有阶段均为 BLOCKED_OFFLINE_GATE，登记批准额度为零。

Phase 9 历史真实配对 Input 减少 5.51%、Uncached Input 减少 32.64%、Tool Calls
增加 51.72%、端到端时间增加 15.35% 的结果保持有效。本轮批处理和图缓存的
本地结果不能换算为实际模型累计 Token 或修复成功率。原 15 项 Benchmark 的
EDA 资格及四份历史候选的 496/496 独立回归证据保留。本轮新增六任务真实解析
以及 Python 合同测试，未修改私有 RTL 或新增 VCS 候选回归。

## 复现与收口

使用可信封签目录，依赖和路径见 [Phase 0–2](phase0-2-report.md) 和
[Phase 9 实验设计](experiment-design.md)。第二轮实际私有结果路径：

- `/var/tmp/aicflow-v11-phase10-audit`：逐层失效审计和基线封签。
- `/var/tmp/aicflow-v11-phase16-first`：第一次实际排序消融，含负面结果。
- `/var/tmp/aicflow-v11-phase16-final`：固定最终排序消融及 SHA-256 冻结。
- `/var/tmp/aicflow-v11-phase16-context`：固定排名上下文重放、缓存命中收据。
- `/var/tmp/aicflow-v11-phase17-plan.json`：真实模型实验预登记，门禁失败。

```bash
python -m runtime.phase16 --catalog <ready-catalog.json> \
  --annotations <development-annotations.json> --baseline <frozen-phase9-ranks> \
  --freeze <phase10-freeze.json> --output <new-private-offline-dir> --jobs 3
python -m runtime.phase16_context --catalog <ready-catalog.json> \
  --annotations <development-annotations.json> --ranks <frozen-phase16-dir> \
  --output <new-private-context-dir> --cache <trusted-cache-dir> --jobs 3
python -m runtime.phase17 plan --catalog <ready-catalog.json> \
  --history <historical-normalized.json> --phase9-results <phase9-results.json> \
  --offline <frozen-phase16-summary.json> --output <new-plan.json>
./aicflow analyze <public-packet> <hardware-config.json> --ranking-mode R5 \
  --graph-cache <trusted-cache-dir> --output <private-result.json>
python -m pytest -q tests
```

阶段门槛失败时运行 Phase 17 launch 会在任何真实模型启动前退出。V1.1 当前仍保持
工程候选版本，后续应以公开协议约束、真实动态路径可信度和候选聚合粒度为研究重点，
开发集合维持冻结评估，独立盲测继续保持隔离。详见 [验收清单](release-checklist.md)。
