# Phase 16H–16L 第四轮离线验收

正式候选为预登记的 R10/E4-trace，冻结实现 commit `1953642`（见 [配置预登记](phase16H-L-preregistration.md)）。六项开发任务全部执行，九项 held-out 未投入分析和评价；实际新模型会话 0。正式研究门禁 **BLOCKED_OFFLINE_GATE**。

## Phase 16H — 复现与异常传播修复

在第三轮 commit `7634990` 的独立 checkout 重跑全部六个任务。R0–R9 的所有排名记录、所有证据 query 结果与第三轮逐项完全相等；第四轮也保持所有 R0–R9 排名及分数完全一致。保留 R5 完整候选身份与排序的逐行相等校验。融合与层次排名传播已确认异常的 direct/path/time/confidence 元数据，时序距离绑定同一 seed 的实际 event time。R9 的多样性惩罚保留作对照，R10 采用 flat ranking。

## Phase 16I — 波形观测与公开约束

波形投影加入公开契约引用的信号、位选、时钟、复位和参考波形信号。显式区分 NO_CONTRACT、NO_WAVEFORM、MISSING_SIGNAL、UNKNOWN_CLOCK、NO_VALID_SAMPLE、PASS、VIOLATION、UNMAPPED；对没有有效检查样本的任务保持未知。真实六任务无可确认内部异常，不把正常波形活动解释为故障。

| Task | 候选池 | 波形 | 契约检查状态 | Checker 映射 | 事务 | 局部反事实 |
|---|---:|---|---|---|---|---|
| task01 | 1639 | 有 | NO_CONTRACT | UNMAPPED | MATCHED_LATEST_LAUNCH | UNKNOWN |
| task02 | 830 | 无 | NO_CONTRACT | MAPPED | MATCHED_LATEST_LAUNCH | UNKNOWN |
| task03 | 1561 | 有 | NO_CONTRACT | UNMAPPED | MATCHED_LATEST_LAUNCH | UNKNOWN |
| task04 | 133 | 有 | NO_VALID_SAMPLE | MAPPED | UNKNOWN_IDENTITY | UNKNOWN |
| task05 | 33 | 有 | NO_VALID_SAMPLE, NO_VALID_SAMPLE | MAPPED | UNKNOWN_IDENTITY | UNKNOWN |
| task06 | 2967 | 有 | NO_VALID_SAMPLE, NO_VALID_SAMPLE | MAPPED | UNKNOWN_IDENTITY | UNKNOWN |

## Phase 16J — Checker、事务与反事实分析

- Task02 通过公开 checker 的 status 向量、opcode mask 函数及 TB 的向量绑定，定位到实际单个 busy 信号。事务采用最近匹配 launch，未记录的后续阶段保持 UNKNOWN。Task02 排名 605，未得到足以区分根因的时序证据。
- Task05 从公开 checker 的表达式与日志格式计算 Expected/Observed 的 XOR=1。位 0 精确映射至 DUT 输出。Task01 的 masked XOR 可计算，但 checker 读取的是记分板数据，缺少同一信号的可靠映射，故不强行套用到 RTL。
- Task06 通过公开 checker 局部完成标志的条件更新及 DUT 端口绑定得到响应输出的关联。该关联的后向切片仍有大量候选，无法确定超时发生的内部事务阶段。
- 局部反事实支持单一组合驱动的简单 MUX，在可观测四态已知值、实际值吻合及公开 expected 的条件下检验翻转 selector 能否解释错误。合成 elaborated RTL + VCD 单测通过。六个真实任务没有满足全部条件的可用局部反事实，记为 UNKNOWN。

## Phase 16K — 固定池消融

| 方法 | Task01 | Task02 | Task03 | Task04 | Task05 | Task06 | Top1 | Top3 | Top5 | Top10 | Top20 | Top50 | MRR | RTL recall |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| R0 | 384 | 664 | 486 | 57 | 21 | 4 | 0/6 | 0/6 | 1/6 | 1/6 | 1/6 | 2/6 | 0.0536 | 79.29% |
| R1 | 50 | 436 | 126 | 36 | 12 | 1738 | 0/6 | 0/6 | 0/6 | 0/6 | 1/6 | 3/6 | 0.0237 | 79.29% |
| R2 | 56 | 436 | 133 | 38 | 15 | 1790 | 0/6 | 0/6 | 0/6 | 0/6 | 1/6 | 2/6 | 0.0202 | 79.29% |
| R3 | 14 | 339 | 53 | 27 | 17 | 404 | 0/6 | 0/6 | 0/6 | 0/6 | 2/6 | 3/6 | 0.0319 | 79.29% |
| R4 | 9 | 325 | 39 | 25 | 17 | 488 | 0/6 | 0/6 | 0/6 | 1/6 | 2/6 | 4/6 | 0.0401 | 79.29% |
| R5 | 9 | 324 | 40 | 26 | 17 | 435 | 0/6 | 0/6 | 0/6 | 1/6 | 2/6 | 4/6 | 0.0398 | 79.29% |
| R6 | 66 | 592 | 128 | 16 | 16 | 785 | 0/6 | 0/6 | 0/6 | 0/6 | 2/6 | 2/6 | 0.0252 | 79.29% |
| R7 | 66 | 592 | 128 | 16 | 16 | 785 | 0/6 | 0/6 | 0/6 | 0/6 | 2/6 | 2/6 | 0.0252 | 79.29% |
| R8 | 4 | 547 | 52 | 4 | 9 | 505 | 0/6 | 0/6 | 2/6 | 3/6 | 3/6 | 3/6 | 0.1057 | 79.29% |
| R9 | 54 | 752 | 155 | 2 | 28 | 172 | 0/6 | 1/6 | 1/6 | 1/6 | 1/6 | 2/6 | 0.0946 | 79.29% |
| distance | 53 | 429 | 126 | 36 | 18 | 1658 | 0/6 | 0/6 | 0/6 | 0/6 | 1/6 | 2/6 | 0.0188 | 79.29% |
| random | 138 | 397 | 101 | 25 | 21 | 1178 | 0/6 | 0/6 | 0/6 | 0/6 | 0/6 | 2/6 | 0.0180 | 79.29% |
| wave_activity | 6 | 429 | 11 | 3 | 13 | 1720 | 0/6 | 1/6 | 1/6 | 2/6 | 4/6 | 4/6 | 0.1118 | 79.29% |
| single_static | 25 | 681 | 85 | 2 | 7 | 512 | 0/6 | 1/6 | 1/6 | 2/6 | 2/6 | 3/6 | 0.1163 | 79.29% |
| single_temporal | 4 | 681 | 39 | 2 | 9 | 242 | 0/6 | 1/6 | 2/6 | 3/6 | 3/6 | 4/6 | 0.1487 | 79.29% |
| anomaly_component | 384 | 664 | 486 | 56 | 21 | 264 | 0/6 | 0/6 | 0/6 | 0/6 | 0/6 | 1/6 | 0.0126 | 79.29% |
| specificity_off | 22 | 303 | 64 | 70 | 9 | 1036 | 0/6 | 0/6 | 0/6 | 1/6 | 1/6 | 2/6 | 0.0318 | 79.29% |
| R10 | 11 | 605 | 56 | 5 | 6 | 373 | 0/6 | 0/6 | 1/6 | 2/6 | 3/6 | 3/6 | 0.0800 | 79.29% |
| R10_no_checker | 11 | 605 | 56 | 3 | 8 | 352 | 0/6 | 1/6 | 1/6 | 2/6 | 3/6 | 3/6 | 0.0953 | 79.29% |
| R10_no_transaction | 4 | 550 | 50 | 5 | 6 | 373 | 0/6 | 0/6 | 2/6 | 3/6 | 3/6 | 4/6 | 0.1069 | 79.29% |
| R10_no_anomaly | 11 | 605 | 56 | 5 | 6 | 373 | 0/6 | 0/6 | 1/6 | 2/6 | 3/6 | 3/6 | 0.0800 | 79.29% |
| R10_no_counterfactual | 11 | 605 | 56 | 5 | 6 | 373 | 0/6 | 0/6 | 1/6 | 2/6 | 3/6 | 3/6 | 0.0800 | 79.29% |

R10 平均搜索空间减少 73.96%，平均候选 1193.83。R10 同池低于 R8 和 single-temporal；关闭 transaction 的对照 Top-5 2/6、MRR 0.1069，说明当前事务 producer 关联的加权会产生竞争性错误证据。Anomaly 与 counterfactual 的消融相同，原因是六任务没有符合契约的确认事件或有效局部反事实。以下为冻结后可信 evaluator 的聚合检查，未改变算法配置。

| Task | 有 trace 的候选 | 首相关 trace score | 第一候选 trace score | 首相关 trace 类型 |
|---|---:|---:|---:|---|
| Task01 | 99 | .235 | .368 | transaction |
| Task02 | 392 | 0 | .552 | 无 |
| Task03 | 650 | .225 | .552 | transaction |
| Task04 | 20 | .450 | .667 | checker |
| Task05 | 18 | .567 | .850 | checker |
| Task06 | 1126 | .142 | .425 | checker |

Task02 的首相关候选未被新 Checker/事务 trace 覆盖，但仍在冻结的旧候选池中。Task06 的 Checker trace 覆盖了 1126/2967 条候选，且首相关 trace score 明显低于第一候选。现有距离衰减偏向可观测症状附近的控制/数据路径；更深路径仅凭相连性缺少异常依据。以上是限制本轮效果的实际数据。

### 相同预算的证据装包对照

| 方法 | 初始命中 | 初始 RTL recall | 两次内命中 | 两次 recall | 重复 | Useful RTL bytes | 初始 bytes | 前两次 bytes | 引用错误 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| R10/E0 | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10386 | 22910 | 0 |
| R10/E1 | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10331 | 25532 | 0 |
| R10/E2 | 2/6 | 20.83% | 2/6 | 20.83% | 0.00% | 22.7 | 10308 | 24843 | 0 |
| R10/E3 | 2/6 | 20.83% | 2/6 | 20.83% | 0.00% | 22.7 | 10409 | 24661 | 0 |
| R10/E4 | 1/6 | 4.17% | 2/6 | 20.83% | 0.00% | 22.7 | 10275 | 25204 | 0 |
| R10/E4-trace | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10372 | 25096 | 0 |
| R5/E4 | 0/6 | 0.00% | 3/6 | 24.17% | 0.00% | 28.7 | 10329 | 24826 | 0 |
| R8/E4 | 3/6 | 24.17% | 3/6 | 24.17% | 0.00% | 28.7 | 10320 | 24849 | 0 |
| R9/E4 | 1/6 | 4.17% | 2/6 | 20.83% | 0.00% | 22.7 | 10210 | 24324 | 0 |
| R10_no_checker/E4-trace | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10367 | 24445 | 0 |
| R10_no_transaction/E4-trace | 3/6 | 24.17% | 3/6 | 24.17% | 0.00% | 28.7 | 10363 | 25126 | 0 |
| R10_no_anomaly/E4-trace | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10372 | 25096 | 0 |
| R10_no_counterfactual/E4-trace | 2/6 | 20.83% | 3/6 | 24.17% | 0.00% | 28.7 | 10372 | 25096 | 0 |

所有模式使用相同 200 条候选限制、investigate 12,000 bytes、L2 16,000 bytes；额外查询从 rank 201 开始。Evidence hit 只统计精确 RTL 引用。累计 3797 次引用检查，正式 R10/E4-trace 276 次，均零错误。正式包的初始 recall 由第三轮 4.17% 提高至 20.83%，两次查询命中由 2/6 提升至 3/6。

| Task | R10 首相关排名 | 初始命中 | 初始 recall | 首次命中 query | useful RTL bytes | 分析秒 | 全部消融秒 | 峰值 RSS MiB |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| task01 | 11 | False | 0.00% | 2 | 36 | 15.21 | 18.55 | 468.5 |
| task02 | 605 | False | 0.00% | MISS | 0 | 4.61 | 9.05 | 360.3 |
| task03 | 56 | False | 0.00% | MISS | 0 | 19.02 | 24.95 | 492.4 |
| task04 | 5 | True | 25.00% | 1 | 87 | 0.23 | 1.07 | 88.2 |
| task05 | 6 | True | 100.00% | 1 | 49 | 0.07 | 0.32 | 88.2 |
| task06 | 373 | False | 0.00% | MISS | 0 | 10.33 | 13.40 | 640.1 |

### LOTO / LODO

固定 R10 逐折性能与只在训练折选 R0–R10 的诊断对照如下，未据此切换正式候选。样本为六个开发缺陷，不能据此证明跨设计泛化。

| Fold | 诊断选择 | 固定 R10 MRR | 选择策略测试 MRR |
|---|---|---:|---:|
| task01 | R9 | 0.0909 | 0.0185 |
| task02 | R8 | 0.0017 | 0.0018 |
| task03 | R8 | 0.0179 | 0.0192 |
| task04 | R8 | 0.2000 | 0.2500 |
| task05 | R9 | 0.1667 | 0.0357 |
| task06 | R8 | 0.0027 | 0.0020 |
| NMAForge | R9 | 0.0368 | 0.0088 |
| DSM TX | R8 | 0.1833 | 0.1806 |
| NutShell Cache | R8 | 0.0027 | 0.0020 |

## Phase 16L — 正式验收与 Phase 17

| 指标 | 第四轮结果 | 门槛 | 状态 |
|---|---:|---:|---|
| Top-5 | 1/6 | ≥4/6 | FAIL |
| MRR | 0.0800 | ≥0.40 | FAIL |
| Relevant RTL recall | 79.29% | ≥70% | PASS |
| Task02 日志压缩 | 99.43% | ≥95% | PASS |
| 精确引用错误 | 0 | 0 | PASS |

| 附加工程指标 | 实测 | 目标 | 状态 |
|---|---:|---:|---|
| Top-1 | 0/6 | ≥2/6 | FAIL |
| Initial hit | 2/6 | ≥4/6 | FAIL |
| Initial recall | 20.83% | ≥30% | FAIL |
| Hit within two | 3/6 | ≥5/6 | FAIL |
| Evidence redundancy | 0% | ≤10% | PASS |

全量自动化测试 226 项通过（原 214 项保留）；新增 12 项覆盖契约投影与状态、时间归属、融合元数据、Checker 位差、事务关联、公开 mask 和向量绑定、反事实及 R10 门禁。真实 Task05 CLI investigate 与冻结评估字节数一致（9957 bytes）。

Phase 17 预登记验证通过，数值门禁 3/5，通过不足，所有预登记阶段保持 BLOCKED_OFFLINE_GATE。C/D 优先 Task03、Task02、Task06；历史保守首配对预留 2,174,946 Token，实际批准与新增消耗均 0。真实 Input/Uncached Input/Tool Calls/Wall-clock/Verified Repair 为 NOT_RUN，Phase18 暂缓。

## 复现与封签

所有私有原始排名、源码引用、波形与评价标签留在可信机。第 4 轮冻结文件位于 `/var/tmp/aicflow-v11-phase16l-final`，基线复现目录 `/var/tmp/aicflow-v11-phase16h-reference`。

| 文件 | SHA-256 |
|---|---|
| aicflow-v11-phase16h-reference/generation-freeze.json | `ef142d0fb5f4090e60e2d3b3b52b8fb6cd3fe715eb168908f62f1f1dc5795eee` |
| aicflow-v11-phase16l-final/generation-freeze.json | `57fbce252f28474f8e84a03d7f298f38d2fefb900b3259dff024156a4502b9e5` |
| aicflow-v11-phase16l-final/summary.json | `3d3c9c08b208c588163aedfe0202632f17df8e0b3daa1fbdea5ed60fec399623` |
| tmp/aicflow-v11-phase17-fourth-round-plan.json | `803e9a609ad4ee3c170d452480a291ff008813c47e5b59711e0cb6bd3c53bcc9` |

```bash
python -m runtime.phase16l generate --catalog <ready-catalog> --baseline <phase16g-final> \
  --output <fresh-private-output> --cache <trusted-graph-cache> --jobs 3
python -m runtime.phase16l evaluate --output <fresh-private-output> \
  --annotations <development-only-annotations> --designs <design-groups>
python -m runtime.phase17 plan --catalog <ready-catalog> --history <historical-normalized> \
  --offline <fresh-private-output>/summary.json --phase9-results <phase9-results> --output <fresh-plan>
./aicflow analyze <public-packet> <hardware-config> --ranking-mode R10 --evidence-mode E4-trace --seed-limit 24
```

剩余局限：公开 checker 局部表达式解释仍为保守子集，部分事务失配只能关联工作负载，缺乏确切中间事务身份和进展事件。四态未知、跨时钟和缺失可见数据不能用猜测替代；反事实当前仅适用已知输入的简单 MUX。六任务没有有效异常契约事件，不能证明异常排名收益。下一轮可在独立合成或公开规格/验证数据上验证事务生命周期观测、时钟边界和跨模块条件传播，再预登记固定方案。
