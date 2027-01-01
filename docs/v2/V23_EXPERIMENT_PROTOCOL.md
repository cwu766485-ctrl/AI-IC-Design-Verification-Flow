# V2.3 前端验证协议

本轮从 `8082077` 的 2.x 基线继续，在已含 R1 对照入口的 `aicflow-v2.3`（`39ae4fd`）上执行。正式对照使用已见的 Ibex #907。RTL 来自发布镜像，固定 RTL 基础提交、镜像 ID、数据集和源文件 SHA-256 见 [实验清单](results/v23/experiments.json)。所有分组沿用 [R1 预注册](v2.3-r1-protocol.md) 的公开题面、两份可编辑 RTL、公开仿真和独立 HWE 评测。候选先封存再送独立评测，独立评分在断网容器内运行。

| 组 | 配置 |
| --- | --- |
| A | Sol medium，原生 Codex CLI、常用 shell、公开台架网关 |
| B | Astra ultra 规划加 Sol medium 执行，同类 shell 和网关 |
| C | B 的模型输出与冻结 V1.9 交替进候选槽 |
| D | B 的配置加失败波形、RTL 依赖与公开约束 |
| E | D 的配置加 V2.4 Checker，V1.9 可选 |

每组上限为 350,000 个输入加输出 token、50 个计量工具项、8 次公开验证预算事件、3 个候选槽和 420 秒模型臂时间。缓存输入计入输入 token。CLI 的总消耗按顶层会话事后核算，超限样本保留。C 继承 B 的模型成本，另计两次 V1.9 资格和观测、候选复验及规则生成耗时。独立资格和评测单列。定向激励没有随机抽样，记录 seed 0。模型 seed 缺失。两种模型的单价和实时服务端请求次数均缺失。

A、B 与 C 沿用相同的锚点编辑格式、每文件最多四处单行替换及只读输入。模型可通过公开网关运行自选补丁。沙箱探测逐组验证输入可读、评测区不可读、网络不可用。这里得到的是受同一实验约束的原生 CLI 表现。

## 统计口径

| 指标 | 分子与分母 |
| --- | --- |
| 修复成功率 | 独立通过病例 / 注册病例，另列完成评测的病例分母 |
| 首选成功率 | 首个候选独立通过病例 / 首个候选有独立结果的病例，同时报告覆盖 |
| 公开测试通过率 | 公共台架通过候选 / 公共台架完成判定候选，编译失败单列 |
| 独立评测通过率 | 独立评测通过候选 / 已得到明确独立判定的候选 |
| 错误候选放行率 | 被放行的独立已知错误候选 / 独立已知错误候选 |
| 正确候选保留率 | 放行的独立已知正确候选 / 独立已知正确候选 |
| Token、仿真、耗时 | 总 token、公开尝试与实际仿真分别计数，模型臂与筛选耗时单列 |
| 每题成本 | 资源消耗 / 独立通过题数，零通过时未定义 |
| 独立规则贡献 | 混合组中规则来源完成独立通过且纯模型组没有解决的病例数 |

`NOT_RUN`、预算超限、工具不可用、基础设施异常与功能失败单独记录。报告按病例和重复单列，历史结果保留在原目录。

## 复跑入口

```bash
source ~/.local/aicflow-docker/env
HWE="$HOME/.local/share/aicflow-hwe"
RUN=$(mktemp -d)
export AICFLOW_HWE_LABEL="v23-$(basename "$RUN")"
./aicflow guard --docker-label "$AICFLOW_HWE_LABEL" -- python -m tools.v23_baseline \
  --dataset "$HWE/qualification/cases.jsonl" --out "$RUN/baseline" \
  --v19-dependencies "$V19_DEPENDENCIES" --label "$AICFLOW_HWE_LABEL"

./aicflow guard -- python -m tools.v23_feedback --mode F2 \
  --baseline "$RUN/baseline" --dataset "$HWE/qualification/cases.jsonl" \
  --seed-receipt docs/v2/results/hwe-ibex-pr907-selection.json --out "$RUN/F2"

./aicflow guard -- python -m tools.v23_experiment_report --run "$RUN" \
  --dataset "$HWE/qualification/cases.jsonl" --out "$RUN/normalized" \
  --image-id "$(docker image inspect --format '{{.Id}}' hwebench/lowrisc_m_ibex:pr-907)"
```

独立评分入口与环境配置见 [HWE 运行说明](hwe-ibex.md)。对每组封存后的 `patches.jsonl` 使用单独运行目录，并指定 `--specifics lowRISC/ibex:pr-907`。

## R2 紧凑规划对照

准备 R1 基线目录及冻结规则候选后，用同一份基线运行 A、B、D，再由 B 的封存候选流构建 C。

    for arm in A B D; do
      ./aicflow guard -- python -m tools.v23_feedback --mode "$arm" --profile compact-v1 \
        --baseline "$BASELINE" --dataset "$HWE/qualification/cases.jsonl" --out "$RUN/$arm"
    done
    ./aicflow guard -- python -m tools.v23_compact_compare --baseline "$BASELINE" --run "$RUN"

模型阶段和候选筛选计入同一墙钟上限。独立评测完成后，在对照命令加上 --report "$RUN/summary" 导出 JSON 与 CSV。
