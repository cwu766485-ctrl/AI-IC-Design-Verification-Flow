# R4 使用与复核

## 先读结果

打开 [报告](REPORT_CN.md) 和 [八个会话的逐项数据](sessions.csv)。A 表示原生 CLI，D 表示同一 CLI 自动预装公开证据。单位为 token、次数和秒。模型没有接触额外激励和参考解。此包保留预登记、原始文件摘要、聚合回执和只读分析程序。完整任务、模型交互、补丁、额外评估器、凭据和会话标识不随包分发。

在解压后的 `r4` 目录执行以下命令。Python 3.12 标准库即可，无需联网、模型或仿真器。

```bash
set -euo pipefail
sha256sum -c SHA256SUMS
python3 -B check.py | diff -u sensitivity.json -
```

`check.py` 复核预登记、逐会话表、两份汇总和判据，计算逐一留出结果。它只能验证脱敏包内的一致性。摘要用于识别内容变化，不能独立证明当时的服务端或时钟状态。

## 有原始存档时

将 `ARCHIVE` 指向本机保留的受限存档根目录，目录中应有 `experiment.py`、四个任务目录和 `trial`。不要执行存档内的会话协调器。下面两个程序只读取文件。它们核验冻结内容、计量、隔离证明、原文行匹配、候选件摘要和仿真回执。独立程序还克隆补丁的文本应用过程，并核对零失败时的输出摘要与预期摘要。

```bash
set -euo pipefail
python3 -B score.py "$ARCHIVE" | diff -u summary.json -
python3 -B independent.py "$ARCHIVE" | diff -u independent.json -
```

`seal.json` 的 SHA-256 为 `faae97f5b71ea7aecab5eab5d84e343991ad8112bdc509d8796356d4c91d6434`。`common-task.txt` 是两臂共用的原始指令，随后按题追加相同的首错记录。D 还追加自动生成的证据。冻结代码为 `ef2a2f3f39a7384092e24c2e92ccbd5a958ce915`。环境版本及输入摘要见 `plan.json`。测试回执在 `tests.json`，保留原始 JUnit 摘要，清除了主机信息。

## 在仓库使用自动证据包

在 R4 工作树根目录执行。需要仓库 Python 依赖、Icarus Verilog、vvp 和可创建隔离命名空间的 bubblewrap。这个命令仅运行一次本地公开仿真，生成 `trace.json` 与 `brief.txt`。它不调用模型，也不改动设计。

```bash
set -euo pipefail
umask 077
demo="$(mktemp -d)"
printf '%s\n' 'valid is one when an odd number of data bits are set.' > "$demo/spec.md"
python -B aicflow brief --packet examples/v14r3/packet --spec "$demo/spec.md" --out "$demo/run"
cat "$demo/run/brief.txt"
```

奇偶校验例的首错在从零开始的检查点 5，实际 1、预期 0，异或掩码 1。将 `brief.txt` 放进初始请求，同时保留只读原文件给调试工具查阅。程序不会自动批准或应用模型的建议。

自备输入仅使用可信的自包含测试台。目录严格包含 `unit.sv`、`bench.sv`、`case.json` 三个普通文件。规格放在目录外。输出路径需为输入目录外的新目录。`case.json` 的三个字段为顶层名 `top`、观测名 `observe` 和逐检查点整数序列 `expected`。测试台按连续编号打印 `OBS %0d %b`。输入采样目前支持单一简单实例及简单变量形式的显示语句。遇到不支持的实例写法可能只保留输出数据。保留原始 RTL、规格及完整测试台用于复查。采样不等于已证明的动态因果关系。

仅测新代码可执行 `python -B -m pytest -q tests/test_v14r4_brief.py`。全仓命令为 `python -B -m pytest -q tests`，历史回归依赖原有本地环境。已有的 8 个真实会话无需重跑。
