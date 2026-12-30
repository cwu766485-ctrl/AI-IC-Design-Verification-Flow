# 本地使用与独立复核

反馈 ZIP 内的数值复算可直接运行。完整仿真与测试需本地 AICFlow 研究分支，或在同一 R6 基线 27ccd62 的干净副本中叠加包内的 aicflow、tools、tests 和 docs。以下命令从根目录运行。入口只处理可信、扁平、自包含的 RTL 和测试台。运行条件为 Python 3.12、仓库 `requirements-test.txt`、Icarus 12.0 的 `iverilog` 与 `vvp` 以及可启用非特权用户命名空间的 bubblewrap。版本和程序摘要记录在 [plan.json](plan.json)。下列流程不会连接模型服务。

## 使用一个完整的六文件样例

下列命令生成公开合成示例，在第一个仲裁器故障上构建证据。生成器为评估保留参考实现、标签和额外激励，定位入口仅接收一个故障目录及公开规格。自行验证其他工程时同样只传入允许公开的信息。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -c 'from tools.v15.challenge import generate; from pathlib import Path; import sys; generate(Path(sys.argv[1]))' "$RUN/examples"
CASE="$RUN/examples/cb5b904a3fc19e7d"
python -B aicflow focus build --packet "$CASE/buggy" --spec "$CASE/spec.md" --out "$RUN/observation"
cat "$RUN/observation/brief.txt"
printf '\n'
python -B aicflow focus query --packet "$CASE/buggy" --out "$RUN/observation" \
  --at 4 5 21 --columns in.page in.cmd net.device0.grants --sites device0.grants
python -B aicflow inspect-project read --packet "$CASE/buggy" --out "$RUN/observation" \
  --file leaf0.sv --start 7 --count 11
```

`case.json` 列出 `files`、可选 `headers`、`top`、`observe`、可选 `outputs` 和逐条 `expected`。顶层测试台 `tb` 直接例化一次目标模块。使用 `$display("OBS %0d %b", i, sample);` 从编号 0 开始顺序输出二进制已知值。不能确认直连时，保留宽范围证据。缺少已知期望或无法仿真的工程不能用这一入口判断修复。近期检查点与首次接受请求的时钟可能不同。

构建会写入新目录，保留 `brief.txt`、`selection.json`、`paths.json`、`trace.tsv` 和 `timing.json`。查询前核对输入和对应输出摘要。默认选择首错及相关样本。全部检查通过时没有默认失败窗口，请显式传入 `--at`。查询最多 32 个检查点、返回最多 8,192 字节。编号严格递增。信号用完整层次标识，`--columns` 需要 `in.` 或 `net.` 前缀，`--sites` 去掉前缀。增量格式中的列号从 0 开始，对应表头中 xor 后的第一列。该格式可通过 `tools.v15.windows.unpack` 恢复。静态索引的写入及条件可能不完整，不能当成执行证明。

## 复算已有报告

```bash
set -euo pipefail
sha256sum --quiet -c docs/v1.5/method.sha256
(cd docs/v1.5 && sha256sum --quiet -c SHA256SUMS)
python -B docs/v1.5/check.py
python -B -m tools.v15.trial_check --public docs/v1.5/comparison.json
python -B -m pytest -q tests
```

CSV 是易读副本，JSON 保留更多精度。脱敏结果可重算数值与阈值，不能独立认证服务商的原始回执。原始事件、凭据、真实会话标识和临时目录均不随复核包分发。

## 重建两套离线数据

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v15.validate_challenge --out "$RUN/challenge.json"
diff -q docs/v1.5/challenge.json "$RUN/challenge.json"
python -B -m tools.v15.evaluate --r5-repos "$R5_REPOS" --r6-repos "$R6_REPOS" \
  --save-traces "$RUN/traces" > "$RUN/history.json"
diff -q docs/v1.5/history.json "$RUN/history.json"
python -B -m tools.v15.history_windows --traces "$RUN/traces" \
  --history "$RUN/history.json" > "$RUN/windows.json"
diff -q docs/v1.5/windows.json "$RUN/windows.json"
```

两个仓库根目录按 GitHub 所有者名和仓库名分层，包含 [R5 来源](../v1.4/r5/projects.json) 和 [R6 来源](../v1.4/r6/projects.json) 列出的修复及其直接父提交。工具按原封签校验公开输入，离线读取 Git 对象，不拉取远端。另可在同一受限环境用 `--load-traces "$RUN/traces"` 替换 `--save-traces`。若复用已有采样，需把输出的每条 trace_sha 与原报告比较。第三方 RTL 和原始波形不纳入反馈包。

## 受限端复核

若有本轮原始档案，令 TRIAL 指向含 started.json 的目录，保留相邻的 export/projects.json。以下命令只读已有记录，重算 12 次真实用量、所有公开输入摘要、时间、补丁验证与方向检验。不会执行历史任务。

```bash
python -B -m tools.v15.trial_check "$TRIAL" \
  --seal ca5264cd9eb9a63ef46ef1b085f49513ee48b532de8afde250b5dcc809a5b0a3 \
  | diff -u docs/v1.5/comparison.json -
```
