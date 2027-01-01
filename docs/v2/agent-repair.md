# AICFlow 2.x Agent Harness 与 RTL 修复实验

## V1.9 的实际定位

V1.9 的研究入口 `tools.v19` 从公开故障包固定枚举、排队和验证候选。参数、语句块与条件生成器决定候选空间，唯一公开通过且改动最小的候选才进入额外验证。每臂最多 24 次。新项目由 0/7 到 1/7，唯一增益来自并串转换器的参数化终止条件。实验没有真实 Agent 会话。V1.13 把每臂上限提高到 192 次，在 11 个未见历史项目上仍为 0/11，首轮资格通过的 8 个项目为 0/8。这支持把规则搜索当成可调用的候选来源和独立对照，把跨模块、跨周期的假设与修复交回 Agent。候选空间不足和候选排序不足仍需用消融分别验证。

证据在 `425d71e:docs/v1.9/REPORT_CN.md` 与 `ef311f8:docs/v1.13/README.md`。当前编辑工作区以 V1.1 为基线，V1.9 与 V1.13 在独立研究分支；实验通过固定提交导出研究入口。当前 Git 库另有 NM6008 的 RTL-to-GDS V2 规格分支，这里的工作线是 RTL 调试与修复。

## 相关工作及复现对象

| 文献 | 方法 | 对 2.x 的作用 |
| --- | --- | --- |
| [RTL-Repair · ASPLOS 2024](https://www.asplos-conference.org/asplos2024/main-program/abstracts/) | 模板把定位与局部修改转成 SMT 问题，采用自适应窗口约束搜索。12 个真实缺陷中有 9 个补丁通过给定台架，论文明确讨论过拟合。 | 固定[作者 ASPLOS 工件](https://github.com/ekiwi/rtl-repair/tree/71e1afc0b9a2327d008b46acd415cf3f0343a938)复现传统基线。 |
| [MEIC · ICCAD 2024](https://doi.org/10.1145/3676536.3676801) | Debug Agent 根据代码、需求和工具反馈改写，Scorer Agent 给修复版本打分，迭代可回退。 | 用[作者工件](https://github.com/SEU-ACAL/reproduce-MEIC-ICCAD-24)复演候选迭代。换成确定性排序后的结果另列为 AICFlow 消融。 |
| [VerilogCoder · AAAI 2025](https://ojs.aaai.org/index.php/AAAI/article/download/32007/34162) | 任务—电路关系图组织规划，AST 波形追踪给 Debug Agent 提供信号证据。论文在 VerilogEval-Human v2 报告 94.2%。 | 参考证据接口和工具消融。该实验衡量从规格生成并修正 RTL，历史缺陷修复单独计分。 |
| [UVLLM · DAC 2025](https://pure.york.ac.uk/portal/en/publications/uvllm-an-automated-universal-rtl-verification-framework-using-llm/) | 将 UVM 验证与 LLM 修复接到反馈回路。 | 对照验证和生成的交接方式。有[作者工件](https://github.com/SEU-ACAL/reproduce-UVLLM-DAC-25)。 |
| [Clover · 2026 预印本](https://arxiv.org/html/2604.17288v1) | 主 Agent 在假设树上探索，按操作调度专职 Agent 或符号求解器，用 lint、仿真与参考波形验证。32 题中任一次成功 31 题，平均 pass@1 为 87.5%，每题 10 次，每次上限 30 分钟、200 万 token。 | 最接近混合 Harness 的工作。先复现一个有界的多分支反馈策略。以作者原模型、上下文和预算运行的结果才可作为论文工件复现。 |
| [RTLDetective · 2026 预印本](https://arxiv.org/abs/2611.31709) | 从信号依赖图及波形取证，通过仿真检查中间信号的预期行为，再交给修复 Agent。 | 参考 V2.2 的主动定位和探测预算。 |
| [CirFix · ASPLOS 2022](https://doi.org/10.1145/3503222.3507763) 与 [Strider · IEEE TCAD 2024](https://github.com/hejy47/Strider) | CirFix 用故障定位和搜索修改 RTL；Strider 用信号值转移定位课程作业缺陷。 | 分别提供传统搜索及波形定位参考。 |

## V2.1 双通道候选与独立验证

```mermaid
flowchart LR
    A[公开 RTL、规格、测试与失败日志] --> E[证据引擎]
    E --> H[Astra ultra 假设与验证策略]
    H --> L[Sol medium 开放式补丁]
    E --> R[V1.9 规则候选]
    L --> P[候选去重和预算分配]
    R --> P
    P --> V[公开编译与仿真]
    V -->|失败证据| H
    V -->|封存单一候选| I[独立隐藏回归与适用的形式属性]
```

1. 证据层接收 RTL、公开测试、规格与失败日志。复用现有 Hardware Gateway 的波形窗口、相关信号、源位置和失败证据 ID。每个任务记录输入版本及公开原版是否稳定失败。
2. GPT-6.3 Astra `ultra` 只读提出可检验的假设、具体证据引用和操作意图。GPT-6.2 Sol `medium` 按假设产生 RTL 补丁。在运行时 Harness 中，两者交换可审计的候选信息和验证结果。项目开发入口 `./aicflow orchestrate` 已有阶段分工，但它目前只传递一次通用计划，不能直接用作带密封评估器的实验代理。
3. 从固定 V1.9 提交接入规则候选。候选记录包含 `base_revision`、`source`、`hypothesis_id`、`evidence_ids` 和 RTL diff。隔离应用补丁后按文件路径及结果字节去重，保留所有来源。启动前冻结每源预算及跨源剩余额度的分配规则。
4. 对公开候选顺序做补丁范围检查、compile/elaboration、目标用例重放，并按任务配置跑相关回归。带参数的修复加入参数边界和位宽相关回归。用可复核的测试状态、失败残差和修改规模分配预算；公开通过不唯一时，可请求新的公开判别实验。独立评估器只接收先封存的一个最终补丁，在新树运行有资格的隐藏测试、参数/seed 压力测试和适用的形式属性。单独报告每层 PASS、FAIL、UNAVAILABLE 和 BLOCKED，限定结论对应的规格与覆盖。
5. 执行端仅接触故障树和公开证据，且只提交 RTL 变更。评估器拥有测试、预期值、上游 fix、命令配置和评分记录。隐藏结果不用于重选补丁。若公开证据不足，通过规格或新增独立可验证的公开测试消歧，并保留证据不足的状态。

首轮比较规则通道、LLM 通道、双通道三组。另跑同期原生 Codex 评估完整 Harness 的增益。每题固定工具、公开输入、候选预算、仿真预算和 wall time，匹配适用的 LLM 预算，记录真实 token 与仿真次数。报告每个项目的严格解决率、公开通过而隐藏失败的比例、通过所用成本、基础设施阻塞、成对差值与按项目留一结果。证据层单独做原始日志对结构化证据的消融，避免把底模变化算成算法贡献。

## V2.2 主动取证和真实项目

先在小规模已见开发题中复演 RTL-Repair 和 MEIC。通过原版失败、参考版通过，再运行固定预算的候选策略，分别报告重放测试和再现论文结果。用 V2.2 的结构化失败信号和可辨别假设的仿真实验推动下一轮，比较相同预算下的单次候选、线性重试和有界分支。无 Golden RTL 时，可以从协议不变量与规格导出可检验的假设。临时强制某个内部信号值仅用于定位，交付补丁还须在没有干预的回归上满足同一验收要求。主问题是加入硬件证据和两路候选之后，每个可靠修复需要多少 token、工具调用和仿真时间。

将 [HWE-Bench](https://arxiv.org/abs/2604.14709) 引入仓库级评价。它从六个项目的历史 PR 构造 417 题，使用原项目仿真与回归。使用 [v1.1](https://pku-liang.github.io/hwe-bench/v1.1.html) 作为工程目标，另保留论文 v1.0 的复现口径。v1.1 更新了 188 题的隐藏测试，数据提交可从[发布记录](https://huggingface.co/datasets/henryen/hwe-bench/commits/main)的 `ef3f000` 定位。固定数据修订、容器镜像摘要、构建及评分脚本。开发阶段先选少量普通功能类 Verilog/SV 任务检查管道，正式评估按项目分离开发和留出。保留原始任务数量、排除原因、blocked 数和独立资格回执。构建入口参照 [Harbor 工件](https://github.com/pku-liang/hwe-bench#quick-start)。

## 本地运行

在 WSL 调查期间，F 盘挂载于 `/mnt/f`。重型操作和编排使用 `./aicflow guard -- <命令>`。启动前和运行中每秒检查可用字节，低于十进制 20 GB 或挂载丢失时停止受监控的前台进程组。Docker 或 Harbor 集成时还须注册对应 job/container 的取消与清理，宿主进程组停止不能保证 daemon 中的容器停止。

当前已用冻结 V1.9 原始回执重算出 0 → 1 → 1 的七题结果。它是旧回执复核。要把真实模型、完整工件和 HWE-Bench 纳入发布指标，仍需各自的运行回执。

RTL-Repair 的首个本地资格用例选自 FPGA-debugging 子集的 `axis-adapter-s3`。从固定 ASPLOS 提交解压工件后，可运行以下命令。入口检查原版、故障版、作者测试台和作者 CSV 判据的摘要。资格要求参考 RTL 匹配判据且故障 RTL 发生可定位的输出失配。公开判据只用于这次工件复演。

```bash
./aicflow guard -- python -m tools.rtl_repair_replay \
  --artifact /path/to/unpacked/rtl-repair \
  --out /path/to/new/replay-directory --simulator iverilog
```

2027-01-01 实测使用从源码构建的 Icarus Verilog 12.0。参考版通过，故障版在第 8 个零起算记录首次失配。作者比较器在同一行报告 `input_axis_tready` 与 `output_axis_tlast` 不匹配。[资格回执](rtl-repair-axis-adapter-s3.json)。VCS 2023.12 的许可证连接失败。结果覆盖一个历史用例的台架资格，完整 RTL-Repair 求解、LLM 修复及 HWE-Bench 容器评分均待运行。当前系统未发现 Docker 入口或 socket。

许可证恢复后，VCS 重放及 Astra/Sol 单案例编排已运行。候选和后续跨参数复验证据见 [2.1 / 2.2 实验报告](axis-pilot.md)。
