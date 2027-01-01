# V2.4 候选集成及开发集回归

Ibex 选补入口在公开验证前调用 Checker。硬错误或模拟反例拒绝，静态疑点随候选传递，候选沿用已有排序与 SHA-256 封存。V2.4 E 入口复用 D 的模型流，可开关 V1.9。两次 D 都超出注册预算，E 尚未送独立评测。

| 开发样本 | 无 Checker | 有 Checker | 额外仿真 |
| --- | --- | --- | ---: |
| Ibex 当轮 A 封存候选 | 放行且官方通过 | 同一哈希保留 | 1 |
| Ibex 当轮 B 封存候选 | 放行且官方通过 | 同一哈希保留 | 1 |
| Ibex 当轮 B 加规则 | 模型补丁放行，规则补丁公开编译失败 | 模型补丁保留，规则补丁在 Checker 编译阶段拒绝 | 1 |
| Ibex 历史公开探测候选 | 放行，历史官方失败 | 仍放行 | 1 |

Ibex 的独立已知正确候选按唯一哈希保留 2/2。唯一独立已知错误候选仍被放行，错误放行是 1/1，拒绝是 0/1。C 的规则编译错误在两条路径都被拦截。离线 A、B 的筛选加 Checker 分别用 0.131 秒和 0.126 秒，无 Checker 分别用 0.021 秒和 0.020 秒。 [A 配对](results/v24/paired-A.json) · [B 配对](results/v24/paired-B.json) · [V1.9 开关](results/v24/paired-B-v19.json) · [历史回放](results/v24/checker-replay-iverilog.json)

## 实际 RTL 发现

- **WB2AXIP axi-stream-s2**。24 位、启动等待 5 的定向激励在第 17 至 18 个采样边沿中观测到，下游仍背压时 TLAST 从 0 变 1，数据保持为 7。参考与封存模型版均保留。VCS SVA 与波形判定一致。 [Icarus](results/v24/checker-replay-iverilog.json) · [VCS](results/v24/checker-replay-vcs.json)
- **RTL-Repair axis-adapter-s3**。32→8 位、1 字节帧接 3 字节帧的激励中，故障版首个有效字节缺失 TLAST。V2.1 和 V2.2 封存候选都重复传输了 0x1b，替代第二帧预期的 0x20。两个模拟器判定一致，参考版在相同激励下通过。V2.2 的该补丁此前通过了多拍留出。 [Icarus](results/v24/axis-contract-iverilog.json) · [VCS](results/v24/axis-contract-vcs.json)
- **RTL-Repair axis-frame-fifo-d11**。公开回放重新通过资格。故障版在第 1 条记录的 drop_frame 失配。 [Icarus](results/v24/axis-frame-fifo-d11-iverilog.json) · [VCS](results/v24/axis-frame-fifo-d11-vcs.json)
- **HWE 历史封存候选**。独立复评为 Ibex #54 通过、#907 失败、#1383 通过，CVA6 #3059 通过。CVA6 #3107 保留此前的镜像下载异常。 [Ibex](results/v23/score-historical-ibex.json) · [CVA6](results/v23/score-historical-cva6.json)

## 复跑

    ./aicflow guard -- python -m tools.v24_checker_replay --simulator iverilog \
      --run "$RUN" --out "$RUN/checker-replay" --proposals "$FROZEN_ARM_JSON"

    ./aicflow guard -- python -m tools.v24_axis_replay --artifact "$RTL_REPAIR_ARTIFACT" \
      --simulator vcs --out "$RUN/axis-contract" \
      --selection docs/v2/results/axis-v21-selection.json docs/v2/results/axis-v22-selection.json

    ./aicflow guard -- python -m tools.v24_full_arm --baseline "$RUN/baseline" \
      --structured "$RUN/D" --out "$RUN/E"

RUN 需包含 V2.3 基线和同仿真器 WB2AXIP 回放。FROZEN_ARM_JSON 为含 attempts 的单臂回执。 [固定工件的复跑说明](development-comparison.md)
