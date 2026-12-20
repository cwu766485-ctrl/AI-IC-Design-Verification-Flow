# 复核和复现

本目录是独立的补充研究。禁止拿这些样本给原六题、九题或真实 Agent 验收补分。适用代码见 `tools/v12/transfer/`，预登记文件为 `configs/v1.2/transfer.json`。原 V1.2 的 `runtime/`、正式判定器和六题回执保持原样。

## 使用现有证据

在含完整 Git 历史的 V1.2 工作树根目录运行。设 `RUN` 为本机进度记录中的 `trial` 目录，Python 环境如下一节所示。只读复核不会重评或启动仿真。

```bash
python - "$RUN" <<'PY'
from pathlib import Path
import sys
from runtime.phase16 import digest, read
from tools.v12.transfer.diagnose import explain
run = Path(sys.argv[1]).resolve()
docs = Path("docs/v1.2/transfer")
assert explain(run) == read(docs / "frontier.json")
assert read(run / "predictions.json") == read(docs / "predictions.json")
for name in ("summary.json", "families.csv", "stress.csv", "traces.csv"):
    assert digest(run / "evaluation" / name) == digest(docs / name)
assert read(docs / "summary.json")["predictions"] == read(run / "predictions.json")["predictions"]
print("verified")
PY
```

## 从零复现补充数据

- Rocky Linux 8.10，Python 3.12.13，pyslang 12.2.0，pyvcd 0.5.2。使用独立 Python 环境及仓库 `requirements-test.txt`。本机额外依赖路径用 `PYTHONPATH` 指定。
- 仿真命令为 `iverilog -g2012 -s tb -o design.vvp design.sv bench.sv` 和 `vvp -N design.vvp`。使用 [Icarus Verilog 12.0 源码](https://deb.debian.org/debian/pool/main/i/iverilog/iverilog_12.0.orig.tar.gz)，SHA-256 为 `a68cb1ef7c017ef090ebedb2bc3e39ef90ecc70a3400afb4aa94303bc3beaa7d`。公开包里的 vcs 字符串只用于旧清单解析，未运行商业仿真器。
- 需要 bubblewrap、可创建的无网络命名空间和不带私有数据的 Python 环境。目标机按 `/usr` 和 `/lib64` 布局挂载。隔离失败应保留日志，避免切换到可读取真值的预测进程。
- 算法与生成器提交 `9f8be54fa950ff7ffb85ade8463a4064140cc3e8`，对 ASCII 完整提交号取 SHA-256 前 64 位大端整数，正式种子为 `11350097218384594420`。原始仿真日志和参考修复仅在 oracle 侧。公开 VCD 仅归一化日期。所有输出使用新目录。

```bash
set -eu
umask 077
python -c 'import pyslang, vcd, pytest'
iverilog -V
vvp -V
PARENT=$(mktemp -d)
RUN="$PARENT/trial"
python -m tools.v12.transfer.experiment prepare "$RUN" --jobs 6
python -m tools.v12.transfer.experiment predict "$RUN" --jobs 4
python -m tools.v12.transfer.score "$RUN"
python -m tools.v12.transfer.experiment diagnose "$RUN"
python -m tools.v12.transfer.diagnose "$RUN"
python -m pytest -q tests --junitxml="$PARENT/tests.xml"
```

`prepare` 要求每个变体均通过单行变异及差分仿真校验。每个公开包只有故障 RTL、公开上下文与配置。静态上下文是标准化的接口角色示例，未用这个模板驱动 DUT。动态上下文包含实测波形、角色和规格。控制臂使用相同的公开输入。主比较采用 R11 顺序、P1 加 R13 策略及冻结的新静态排序。三次查询均调用实际 HardwareDebug 接口，初包预算为 12,000，第二包使用 L2，第三包只作诊断。

`predict` 将公开包只读挂载到独立进程。允许挂载的代码见 `predictions.json`。正反序每份分支预测必须完全相同。`score` 先核对输入、预测和仿真，再新建评价目录，已有目录不会被覆盖。原历史评价入口不在命令中。`diagnose` 是事后只读归因，另存裁剪前索引。它不会修改候选、扩大正式预算或重发查询。

复现时先比较 `inputs.json` 和 `predictions.json`。若不同，检查 Icarus 版本、VCD 头、Python 和依赖版本，保留差异。不同版本不得混合计算。表中命中按同文件源码区间与单行真值相交判断。有效主分母为八个设计族，每族内 12 个突变等权，每个突变内两个命名等权。
