# V2.3 与 V2.4 紧凑规划复跑

R2 保留 Ibex #907 的公开题面、故障 RTL、锚点格式、三候选槽、三次模型自选探测及官方评分。每臂合计输入加输出 350,000 token，缓存输入包含在内。计量工具项上限 50，端到端模型及筛选上限 420 秒，公开验证事件上限 8 次。公开资格控制单独收费。R1 超限结果继续保留。

| 组 | R2 配置 |
| --- | --- |
| A | 原生 Sol medium，完整的现有本地 shell 和公开仿真网关 |
| B | Astra Ultra 直接接收同一题面的逐行编号 RTL，向 Sol medium 交接短计划 |
| C | B 输出与同版本冻结的 V1.9 规则候选交替尝试，继承 B 成本并计入规则生成和观测 |
| D | 与 B 相同的模型、交接和执行配置，另外接收公开结构化 RTL 与波形证据 |
| E | D 模型流不变，增加 Checker，另保存开关 V1.9 的配对回放 |

B 和 D 的规划阶段关闭 shell，避免反复提交源码和工具上下文。交接上限为 2,400 UTF-8 字节。Sol 执行阶段保留原工具网关，按 Astra 已用量计算剩余 token 与工具额度。CLI 在阶段完成后报告 token，因此可能先发生超额消耗。超限的模型流不进入封存和评分。R2 发现、预算变化与修复率均独立于 R1 报告。

## 复跑命令

先用 V2.3 基线入口准备 BASELINE 目录及冻结规则候选，然后执行：

    for arm in A B D; do
      ./aicflow guard -- python -m tools.v23_feedback --mode "$arm" --profile compact-v1         --baseline "$BASELINE" --dataset "$HWE/qualification/cases.jsonl" --out "$RUN/$arm"
    done
    ./aicflow guard -- python -m tools.v23_compact_compare --baseline "$BASELINE" --run "$RUN" --with-v24

各组独立评分使用完成选择后生成的 selection/patches.jsonl，并设独立目录和 Docker 标签。 [独立评分命令](hwe-ibex.md)

V2.3 分支可省略 --with-v24，只运行 C 和 A–D 对照。
