# AICFlow 2.x 开发集对照

## V2.1 规则、LLM 与混合候选

在已见的 RTL-Repair `axis-adapter-s3` 上接入冻结 V1.9 生成器 `f1faa5ab3e1b45c721764aad86b031477c8c95d3`。规则入口复用作者台架的采样边沿，将六个输出打包成 13 位观察序列，先核对参考版通过、故障版失败。三组共同用作者原始台架的完整 CSV 判定候选。

A 依次取 V1.9 新通道和继承通道的提案，B 使用一次真实 Astra `ultra` / Sol `medium` 编排的候选，C 交替尝试两条候选流，规则优先。B、C 共用同一批模型候选。各臂最多三个槽位，按应用后的源码摘要去重。公开通过的候选按编辑行数和尝试顺序选择。每臂封存后只复验所选的一个补丁。

| 组别 | 实际尝试 | 公开通过 | 开发台架复验 |
| --- | ---: | ---: | --- |
| A 规则 | 3 | 0 | 无补丁 |
| B LLM | 1 | 1 | PASS |
| C 混合 | 3 | 1 | PASS |

B、C 选出同一个 LLM 补丁。混合组多做两次公开仿真，本题未观察到规则通道收益。三个槽位是相同上限，实际尝试数因候选供应量而不同。此次生成共用 80,568 输入 token，其中 56,976 来自缓存，输出 2,409 token。用记录的模型候选离线重放，三组的候选、选择和复验结论一致。

另跑 V1.9 原版完整搜索，保留原有估算、排序和组合。24 个候选均未形成可提交补丁，包含原始观测共 25 次 Icarus 运行。完整搜索和三槽对照分别计分。

[三组回执](results/axis-abc-comparison.json) · [模型提案](results/axis-abc-llm-proposals.json) · [V1.9 完整搜索](results/axis-v19-source-summary.json)

## V2.2 状态反馈与结构化反馈

两组使用相同的 2.1 种子补丁、公开测试、短帧探测协议、Astra/Sol 档位和候选格式。每组一次规划和一次候选生成，最多三个候选。两组都看到短帧探测失败，结构化组另收到 `width=4 length=1 byte=0`。两组各交付一个不同摘要的候选，均通过公开仿真、短帧探测及多拍开发台架。

| 反馈 | 多拍复验 | 输入 token | 缓存输入 | 输出 token |
| --- | --- | ---: | ---: | ---: |
| 状态 | PASS | 82,869 | 47,910 | 2,370 |
| 结构化 | PASS | 83,020 | 58,517 | 2,435 |

这一对没有观测到成功率差异。实验仅各运行一次，且使用已见开发题。输入缓存不同，无法把缓存后用量差异归因于反馈。

[状态反馈候选](results/axis-feedback-coarse.json) · [复验](results/axis-feedback-coarse-holdout.json) · [结构化反馈候选](results/axis-feedback-structured.json) · [复验](results/axis-feedback-structured-holdout.json)

## 第二个真实历史用例

固定 RTL-Repair `axis-frame-fifo-d11`。Icarus 和 VCS 均确认参考版通过、故障版在零起算第 1 条记录的 `drop_frame` 失配。本轮达到台架资格阶段。当轮环境缺少 Docker，后续容器实验见下节。

[FIFO Icarus 回执](results/axis-fifo-iverilog-qualification.json) · [FIFO VCS 回执](results/axis-fifo-vcs-qualification.json)

## 跨项目用例与容器环境

同一 A/B/C 入口支持 WB2AXIPSP 的 AXI Stream master 缺陷 `axi-stream-s2`。作者工件只附 CSV。第零行作为复位前导，随后在每个周期的上升沿前采样，并用作者 CSV 的所有输入和输出列评分。Icarus 参考版通过，故障版在有效采样的零起算第 41 行 `M_AXIS_TLAST` 失配。另一套背压台架改变数据位宽、启动等待周期和停顿长度。参考版通过，故障版违反停顿期间输出稳定的断言。

Icarus 和 VCS 在三组的每个候选和封存判定上完全一致。A 的三个规则候选均未通过公开回放。B 与 C 选中同一 Astra/Sol 生成的补丁，在新背压台架上均通过。B 尝试一个候选，C 尝试三个。额外跑了冻结 V1.9 的完整搜索，24 个尝试仍无通过候选。首次 Astra 会话因产生工具调用事件被拒绝。重试强化了无工具边界，恢复真实编排。共享候选检查也补齐了 V1.9 使用的可综合转换和位宽函数，再用同一批模型候选在两种仿真器离线复验。这是第二个开发设计的管道结果，仍需按项目留出后才能估计泛化收益。

[Icarus 三组回执](results/wb2axip-abc-iverilog.json) · [VCS 三组回执](results/wb2axip-abc-vcs.json) · [模型提案](results/wb2axip-llm-proposals.json) · [V1.9 完整搜索](results/wb2axip-v19-source-summary.json)

HWE-Bench 使用 Docker 启动每题镜像，评分工具需要可访问的 Docker Engine。Unix socket 通常是 CLI 和 SDK 访问引擎的入口。Windows Docker Desktop 的 WSL 2 后端可以把这个入口提供给 `Rocky-8.10`。启用 Linux 容器、WSL 2 引擎，并在 **Settings → Resources → WSL Integration** 中启用该发行版。回到 Rocky 运行 `docker version`，确认 Client 和 Server 均可见。若只有 Windows CLI 转接，Docker SDK 可能仍缺少可访问的引擎端点。[Docker WSL 2 官方文档](https://docs.docker.com/desktop/features/wsl/) · [HWE-Bench 环境要求](https://github.com/pku-liang/hwe-bench#installation)

Docker Desktop 默认把镜像数据放在 Windows 用户目录所在盘。准备拉取 HWE-Bench 镜像时，同时检查该盘和 F 盘。F 盘守卫管宿主前台进程，Harbor 调用还需要停掉它向 Docker Engine 启动的工作容器。[Docker 数据位置与 WSL 注意事项](https://docs.docker.com/desktop/features/wsl/)

后续已在 Rocky 内配置独立的 rootless Docker，完成三个 Ibex 用例的官方资格检查。[HWE 环境与回执](hwe-ibex.md)

## 复现

使用 Icarus 12.0、bubblewrap，以及安装 `pyslang==12.2.0`、`pyvcd==0.5.2` 的依赖目录。V1.9 从 Git 对象导出，保留原内置隔离。

```bash
./aicflow guard -- python -m tools.axis_repair_arms \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$COMPARISON" \
  --v19-dependencies "$V19_DEPENDENCIES" --simulator iverilog --full-v19 \
  --llm-receipt docs/v2/results/axis-abc-llm-proposals.json

./aicflow guard -- python -m tools.rtl_repair_replay \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$FIFO_QUALIFICATION" \
  --simulator iverilog --case axis-frame-fifo-d11

./aicflow guard -- python -m tools.axis_repair_arms \
  --artifact "$RTL_REPAIR_ARTIFACT" --out "$WB2AXIP_COMPARISON" \
  --v19-dependencies "$V19_DEPENDENCIES" --case axi-stream-s2 \
  --simulator iverilog --full-v19 --llm-receipt docs/v2/results/wb2axip-llm-proposals.json
```

省略 `--llm-receipt` 会使用本机已登录的 Codex 生成新候选。反馈配对通过 `tools.axis_repair_pilot` 的 `--seed-selection`、`--rounds 1` 和 `--feedback coarse|structured` 运行。当前结果用于验证对照管道和记录开发集现象，跨项目效果需要新冻结的项目级留出。

使用固定 Python 依赖运行全量测试，457 项通过，1 项失败。失败为基线已有的 Fusion Compiler PATH 环境断言。试验完成时 F 盘可用 56.9 GB，未触发 20 GB 停止条件。
