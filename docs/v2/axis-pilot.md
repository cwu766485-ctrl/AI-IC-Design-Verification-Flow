# AICFlow 2.1 / 2.2 双模型 RTL 修复实验

实验对象为 RTL-Repair ASPLOS 2024 工件中 FPGA-debugging 子集的 `axis-adapter-s3`，固定工件提交 `71e1afc0b9a2327d008b46acd415cf3f0343a938`。它是上游公开的历史用例。结论以此单一缺陷为单位。[作者工件](https://github.com/ekiwi/rtl-repair/tree/71e1afc0b9a2327d008b46acd415cf3f0343a938/benchmarks/fpga-debugging/axis-adapter-s3)

| 被测版本 | 作者公开台架 | 短帧背压 | 独立多拍留出 |
| --- | --- | --- | --- |
| 故障版 | FAIL | FAIL | FAIL |
| 作者参考版 | PASS | PASS | PASS |
| 2.1 封存候选 | PASS | FAIL | 未运行 |
| 2.2 封存候选 | PASS | PASS | PASS |

## 2.1 公开验证

VCS V-2023.12-SP1 复现作者台架。参考版匹配 CSV，故障版最早在零起算第 8 条记录的 `input_axis_tready` 失配。Icarus 12.0 给出同样判定。

Astra `ultra` 使用公开故障版 RTL 和失配位置提出假设，Sol `medium` 使用同一输入及假设交付候选。模型调用在空目录运行，关闭本地 Shell、插件、应用和搜索，参考 RTL、作者 CSV 和额外台架均未放入提示。候选经过锚点检查、去重和 VCS 公开仿真。候选提交由源码摘要绑定。

首次编排生成一个四处改动的候选。它通过作者台架，却在独立短帧台架的 32→8 位、单字节帧上失败。该结果给出了一个可重放的过拟合样本。VCS 与 Icarus 均在第一个输出字节观察到断言失败。VCS 在该环境中可对 `$fatal` 返回零，验证入口按明确的台架断言和成功标记判定。

[VCS 基线](results/axis-vcs-baseline.json) · [2.1 候选及 token 回执](results/axis-v21-selection.json) · [VCS 短帧回执](results/axis-v21-short-frames-vcs.json) · [Icarus 短帧回执](results/axis-v21-short-frames-iverilog.json)

## 2.2 公开探测与新留出

将已揭晓的短帧台架转为公开探测，覆盖 32→8、64→8、全部连续尾字节长度和周期性背压。先用同一台架重放 2.1 的封存候选，再将公开失配反馈给 Astra 与 Sol。候选须同时通过作者台架和短帧探测，之后冻结至 `frozen_axis_adapter.v`。

独立留出使用 16→8、128→8 位，两拍事务、不同尾字节长度与确定性伪随机背压，共 36 个包。这个台架的输入比率、事务模式和背压序列没有传给模型。先验证参考通过、原缺陷确实失败。它测量所列配置和协议行为的迁移，仍只覆盖同一设计。

校正后的编排在一轮生成一个候选，公开验证通过后以 SHA-256 `9941a0ab8145a2d8933fb93641480048ce9796143f56b60df57a9588451496f6` 封存。VCS 和 Icarus 都通过独立多拍留出。故障版均在 16→8 位的第一个包、零起算第 2 个字节失败。使用存档编辑重建同一摘要的源码，Icarus 的公开、探测及留出回放再次通过，留出 JSON 逐字节一致。

[2.2 候选及 token 回执](results/axis-v22-selection.json) · [VCS 多拍留出](results/axis-v22-multibeat-vcs.json) · [Icarus 多拍留出](results/axis-v22-multibeat-iverilog.json)

首次 2.2 工程调试运行仅在仿真进程异常退出后读取失败标记。VCS 返回零后，断言结果被记成 `BLOCKED`，模型没有收到准确的第一个短帧失配。校正后无论退出码如何都读取台架日志，并把合法候选的单行长度上限从 240 调整到 400，同时在提示中明示格式限制。保留这个未选出补丁的调试运行和成本。由于反馈与格式限制同时变化，单案例结果不能单独归因于反馈。[首次 2.2 调试回执](results/axis-v22-instrumentation-attempt.json)

| 运行 | 模型阶段 | 输入 token | 其中缓存 | 输出 token |
| --- | ---: | ---: | ---: | ---: |
| 2.1 | 2 | 80,681 | 56,972 | 2,596 |
| 2.2 首次调试 | 4 | 166,256 | 117,097 | 7,377 |
| 2.2 校正后 | 2 | 82,993 | 58,533 | 2,287 |

## 运行方式

以下命令需要可用的 VCS 许可证、支持指定模型的 Codex 登录和解压后的公开工件。F 盘低于 20 GB 时守卫停止受监控进程。

```bash
./aicflow guard -- python -m tools.axis_repair_pilot \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$V21" --simulator vcs

./aicflow guard -- python -m tools.axis_repair_pilot \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$V22" --simulator vcs --seed-selection "$V21"

./aicflow guard -- python -m tools.axis_repair_holdout \
  --artifact "$RTL_REPAIR_ARTIFACT" --selection "$V22" --out "$HOLDOUT" \
  --simulator vcs --suite multi-beat
```

无需再次调用模型即可从回执重建补丁，再用同一个留出入口复验。

```bash
./aicflow guard -- python -m tools.axis_repair_pilot \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$V22_REPLAY" --simulator iverilog \
  --replay-receipt docs/v2/results/axis-v22-selection.json

./aicflow guard -- python -m tools.axis_repair_holdout \
  --artifact "$RTL_REPAIR_ARTIFACT" --selection "$V22_REPLAY" --out "$HOLDOUT_REPLAY" \
  --simulator iverilog --suite multi-beat
```

本轮全量 Python 测试 393 通过、31 跳过、2 失败。两项失败可在此次研究改动以前的基线复现，分别是受当前环境影响的 Fusion Compiler PATH 断言和缺失 `pyvcd`。后续已接入固定 V1.9 并运行双通道和反馈对照，见 [开发集对照](development-comparison.md)。论文级比较仍需同期原生 Codex 对照、重复运行与按仓库留出。当前系统无 Docker 入口，HWE-Bench 容器评分尚未运行。
