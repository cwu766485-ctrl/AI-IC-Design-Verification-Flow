# R5 使用和复核

## 只读复核结果包

解压进入 `r5` 目录。以下命令仅使用 Python 3.12 标准库和常用命令行工具，不启动模型或仿真。

```bash
set -euo pipefail
sha256sum -c SHA256SUMS
python3 -B check.py | diff -u summary.json -
```

`plan.json` 是原始预登记，`seal.json` 记录预检、计划和响应格式的摘要，`closed.json` 记录六份原始配对回执摘要。`sessions.json` 是脱敏后的逐会话结果，`independent.json` 来自另一份读取原始事件流的程序。`check.py` 用两份记录交叉计算批次门槛、逐题门槛、多文件组、顺序分组、按 GitHub 所有者分组及逐一留出。所有者分组用于检查仓库间关联，不能识别全部共同作者和代码复用。公开包可检查数字一致性，不能充当服务商独立见证。

## 复现真实上游缺陷

本轮冻结代码为 `4ce8f10cd77a322bfc079b33918fd3b6e5ebd74e`。在含有此版本多文件工具的 AICFlow 工作树根目录运行。需要 Python、仓库依赖、同一前缀的 Icarus Verilog 和 vvp，以及允许创建隔离命名空间的 bubblewrap。具体版本见 `plan.json`。可将 `REPORT` 改成解压出的 r5 目录。

```bash
set -euo pipefail
REPORT=docs/v1.4/r5
# REPOS 指向本地 Git 仓库的共同父目录，子目录按所有者/仓库名排列
python -B "$REPORT/replay.py" --repos "$REPOS" | diff -u "$REPORT/replay.json" -
# 没有本地仓库时，可用下列命令替代上一行
# python -B "$REPORT/replay.py" --fetch | diff -u "$REPORT/replay.json" -
```

显式指定 `--fetch` 时会在临时目录从 GitHub 读取六个项目固定提交及其父提交，仅保留两层 Git 历史。本轮在本地六个 Git 仓库上全部复核通过。在线拉取曾遇 GitHub 连接超时，离线复核需预先保存两个提交。程序核对直接父提交、Git 对象和预登记的文件摘要。原始 RTL 归各自上游所有，反馈包只含来源、摘要、自编规格及公开测试。版本、父提交及原始路径见 `projects.json`。文件经预登记的 SHA-256 校验后写入临时目录，仿真器在断网隔离环境中运行。可加 `--project 4` 只检查一个项目，输出为相应子集。这个复现独立于模型试验，验证的是原件与已知上游修复，无法复现随机的模型决策。

## 同机复核受限存档

把 `ARCHIVE` 指向含有 `trial`、六个任务目录和协调器的原始存档。以下第一项只重放本机的公开上游数据。后两项读取原有事件，不会执行存档中的程序、重新仿真候选或发送请求。

```bash
set -euo pipefail
REPORT=docs/v1.4/r5
python -B "$REPORT/replay.py" --archive "$ARCHIVE" | diff -u "$REPORT/replay.json" -
python -B "$REPORT/score.py" "$ARCHIVE" | diff -u "$REPORT/sessions.json" -
python -B "$REPORT/independent.py" "$ARCHIVE" | diff -u "$REPORT/independent.json" -
```

如需重算附加诊断，可执行 `python -B "$REPORT/diagnostics.py" "$ARCHIVE"`。最后一个事件与落盘时间差取自原始文件时间戳，存档复制若重置时间戳会影响该字段。它不参与门槛判定。

原始补丁、交互记录、会话标识和额外验证集不随包分发。试验启动权限已经用毕，不执行原始协调器。脱敏结果中 `passed` 仅表示满足资源限制且两套检查通过。还须阅读报告中的语义复核和限制。

## 对本地可信 RTL 使用新命令

```bash
python -B aicflow brief-project --packet "$PACKET" --spec "$SPEC" --out "$NEW_OUTPUT"
python -B -m pytest -q tests/test_v14r5_packet.py
```

输入是扁平目录，严格包含 `case.json`、`bench.sv`、所有编译文件及显式头文件。规格位于目录外，输出需为不存在的新目录。元数据参照 `public/1/case.json`。按编译顺序填写 `files`，被包含的文件单列 `headers`。设计顶层 `top` 在测试台 tb 下直接实例化一次。用 `observe` 指出观测口，组合观测可用 `outputs` 列出相关输出端口。预期值 `expected` 按从零开始的连续检查点给出。使用简单的 `$display("OBS %0d %b",i,sample);` 以输出定宽、无未知位的观测。仅支持受信任的自包含项目，尚不支持任意工程脚本、外部库和 UVM 测试台。

命令生成 `trace.json`、`selection.json` 和 `brief.txt`。它只运行一次原件仿真，不向外发送内容。把摘要和只读项目一起交给开发工具即可。检查 `mode`、`truncated` 和行号，必要时回到原文件。输入引脚采样属于观测当时，可能晚于真正的事务发生时刻。结构可达也无法证明某条分支实际执行。原单文件入口 `aicflow brief` 与默认流程均未改变。
