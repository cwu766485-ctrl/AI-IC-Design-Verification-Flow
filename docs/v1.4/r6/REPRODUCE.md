# 复核 R6

## 只读核算

解压后进入 `r6`，使用 Python 3.12 和标准命令行工具。下面各项都不会启动模型。

```bash
set -euo pipefail
sha256sum --quiet -c SHA256SUMS
python -B check.py | diff -u summary.json -
python -B analysis.py | diff -u analysis.json -
python -B verify_checks.py
```

`seal.json` 锁定试验前的计划、输出格式、六个独立样本及隔离预检。计划锁定同一条公共指令、协调器、工具链、源文件、规格和验证输入的摘要。`sessions.csv` 每行对应一次实际请求。`sessions.json` 的用量由 `score.py` 从受限档案重算，`independent.json` 由 `independent.py` 独立读取事件、逐行补丁和测试回执得出。`check.py` 对照两份记录和 CSV，复算全部门槛、顺序、规模、逐一留出的结果。脱敏包能复核算术及一致性，不能替代服务商证明或原始回执。

## 重建开源历史故障

在含 `b8ae2eb8d63f163374baaa8940fcb364337e28d4` 代码的 AICFlow 工作树根目录操作。设置 `REPORT` 为解压目录或仓库里的报告路径。需要 `plan.json` 所列的工具环境，含 Python、pyslang、同一前缀安装的 Icarus 和 vvp、可建立离线命名空间的 bubblewrap。

```bash
set -euo pipefail
REPORT=docs/v1.4/r6
# REPOS 目录内按所有者/仓库名放置 Git 仓库，需包含修复和直接父提交
python -B "$REPORT/replay.py" --repos "$REPOS" --evidence | diff -u "$REPORT/replay.json" -
```

`--fetch` 可替换 `--repos "$REPOS"`，仅在显式使用时通过 GitHub 下载固定提交和两层历史。联网受限时优先用本地仓库。可用 `--project 1` 单独复核一题，输出对应子集。脚本检查直接父提交、逐文件 Git 对象与 SHA-256，在隔离目录编译上游故障版及修复版，重新采集故障版的观测，对照原始输出、首错和摘要。上游许可随各自版本保留。包内只附来源、摘要、自编公开测试及规格，未再分发第三方 RTL。

`replay.json` 内的 `window_bytes` 取首错前两条开始的最多五条记录及完整表头，靠近开头时从零开始。`same_data_json_bytes` 是将相同检查点、预期、实际值、引脚和内部探针写成单行 JSON 的体积。两者只描述读数开销，不计入实际模型用量。带 `--evidence` 的重放耗时也不进入正式指标。

## 同机受限审计

原始回执、补丁和额外检查留在本机私有档案，指定 `ARCHIVE` 后可执行下列离线复核。第一项仅仿真上游公开对照件。其余项只读文件。

```bash
set -euo pipefail
REPORT=docs/v1.4/r6
python -B "$REPORT/replay.py" --archive "$ARCHIVE" --evidence | diff -u "$REPORT/replay.json" -
python -B "$REPORT/score.py" "$ARCHIVE" | diff -u "$REPORT/sessions.json" -
python -B "$REPORT/independent.py" "$ARCHIVE" | diff -u "$REPORT/independent.json" -
python -B "$REPORT/diagnostics.py" "$ARCHIVE" | diff -u "$REPORT/diagnostics.json" -
```

最后一项的文件时间差仅供诊断，复制档案若改变时间戳会影响此值。不要执行存档协调器。上述命令不会重启订阅会话。公开重放衡量相同输入下的硬件结果，不会复现随机的模型决策。

## 使用按需调试入口

```bash
python -B aicflow inspect-project build --packet "$PACKET" --spec "$SPEC" --out "$OUT"
python -B aicflow inspect-project read --packet "$PACKET" --out "$OUT" --start 0 --count 5
python -B aicflow inspect-project read --packet "$PACKET" --out "$OUT" --file "$FILE" --start 1 --count 12
python -B -m pytest -q tests/test_v14r5_packet.py tests/test_v14r6_observe.py
```

`PACKET` 是可信、扁平的自包含输入目录，含 `bench.sv`、`case.json`、清单中的 RTL 和头文件。结构示例见 `public/1`，需另取上游源文件并把规格放在目录外。`SPEC` 为独立规格文件，`OUT` 应为尚不存在的新目录。测试台 `tb` 直接例化一次设计顶层，使用简单的 `$display("OBS %0d %b", i, sample);` 依次输出无未知位的检查值。清单列出编译顺序、头文件、设计顶层、观察端口和期望值。复杂工程脚本、任意 UVM 工程以及带外部依赖的工程不在适用范围。

生成的 `brief.txt` 含故障摘要和原始行号，`selection.json` 记录预算、截断及选中的行，`paths.json` 记录候选写入和条件位置，`trace.tsv` 每条检查点占一行。观察点从 0 开始，源文件物理行从 1 开始。每次读取最多 32 行、8,192 字节，超限报错，减少行数后可继续。读取前校验输入摘要。探针总数与位宽有上限，匿名生成块无法稳定跨工具绑定时跳过。未知值记为问号，检查点不保证相邻时钟或同一事务，静态路径不能证明因果。
