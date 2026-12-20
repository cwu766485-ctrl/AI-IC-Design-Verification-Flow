# V1.2 复现与断点续做

Python 3.12.13、pyslang 12.2.0、pyvcd 0.5.2，依赖见仓库 `requirements-test.txt` 和 `requirements-hardware.txt`。先检查 `python -c 'import pyslang,vcd,pytest'`，从 V1.2 工作树调用模块。历史 Phase19–21 的 `runtime/` 和原协议保持逐字节一致。以下命令只在可信机相应的私有角色执行，所有输出目录均须尚不存在。已正式消费的 R13 评价只读复核封签，禁止重复正式评价。`DEV_CATALOG` 可含保留清单元数据；读取仅限筛选后的开发公开快照。

变量由可信协调器在各进程独立设置。本机路径映射见进度文档，反馈包只保留此参数化命令。`BASE` 原冻结 16R，`OLD_AUDIT`、`OLD_GEN`、`SUPP` 分别是已核验的 Phase20 公共索引、Phase21 P1 生成及侧表。`DEV_ANN`、`DEV_DESIGNS` 仅评价端使用。`RUND` 为结束的第二轮 Task03 历史目录，`HIST_FIRST` 为结束的首轮目录；历史审计独立执行。所有命令不调用模型、不运行私有 DUT。

## 1. 基线与已冻结结果

旧 RC 独立工作树按原 `runtime.phase16r generate`、`tools.phase16r_replay`、`runtime.phase16r evaluate` 入口复现，详见本机 [baseline.md](baseline.md)。新工作树复核既有封签：

```bash
python -m pytest -q tests --junitxml="$RUN/tests.xml"
python -m tools.v12.robustness_probe --output "$RUN/robustness.json"
python -m tools.v12.contract_audit --corpus configs/v1.2/contract-fixtures.json --output "$RUN/contracts"
```

Phase20/21 旧入口为 `tools.v12.offline audit/generate`、`tools.v12.pool_audit`、`tools.v12.static_evaluate`，记录在原阶段报告中。已有合法 P1 及 G21 评价，收口时不执行旧正式评价。

## 2. R13 生成与独立回放

实际命令从 V1.2 工作树使用 `tools.v12.phase23` 新入口（原任务书的 `runtime.v12.offline` 等价入口），继续使用 `HardwareDebug.query` 实际序列化响应。

```bash
python -m tools.v12.phase23 generate --catalog "$DEV_CATALOG" --baseline "$BASE" \
  --previous "$OLD_GEN" --supplemental "$SUPP" --output "$RUN/r13-gen" --cache "$RUN/r13-cache" --jobs 2
python -m tools.v12.phase23 verify --catalog "$DEV_CATALOG" --baseline "$BASE" \
  --previous "$OLD_GEN" --supplemental "$SUPP" --frozen "$RUN/r13-gen" \
  --output "$RUN/r13-verify" --cache "$RUN/r13-cache" --jobs 2
python -m tools.v12.isolated_verify --catalog "$DEV_CATALOG" --baseline "$BASE" \
  --previous "$OLD_GEN" --supplemental "$SUPP" --frozen "$RUN/r13-gen" \
  --venv "$PY_ENV" --dependencies "$PY_DEPS" --output "$RUN/sandbox-run"
```

独立 CLI 重放可加 `strace -f -qq -e trace=open,openat,openat2 -o "$RUN/public-open.trace"`，只保留聚合访问审计。隔离入口以 bubblewrap 把允许的六项公开快照、配置、原冻结工件和依赖只读挂载，同时仅挂载新输出可写目录，无网络。原始正式生成与隔离重放的排名、18 份回复 SHA-256 及累计状态一致。

## 3. 独立评价

以下命令是已执行的正式一次性评价记录，已消费版本不得再执行。数据或实现错误需另行登记并保存原失败回执。评价目录含 consumption.json；原始生成与核验摘要绑定。

```bash
python -m tools.v12.evaluate --frozen "$RUN/r13-gen" --verification "$RUN/r13-verify" \
  --previous "$OLD_GEN" --audit "$OLD_AUDIT" --supplemental "$SUPP" \
  --annotations "$DEV_ANN" --designs "$DEV_DESIGNS" --output "$RUN/evaluation"
```

现在仅复算已公开汇总。宏召回按六题原分母计算，不将候选当作独立缺陷。核对 `evaluation/freeze.json` 的每项 SHA-256 即可确认现有正式结果未被替换。

## 4. 历史重放及只读判定

```bash
python -m tools.final_trial_replay --root "$RUND" > "$RUN/old-replay.json"
python -m tools.v12.replay --history "$RUND" --old "$RUN/old-replay.json" --output "$RUN/replay.json"
python -m tools.phase18_verdict --plan "$OLD_PLAN" --offline "$OLD_EVAL" \
  --history "$HIST_FIRST" --history "$RUND" --tests-passed 451 --tests-total 451 > "$RUN/historical-verdict.json"
python -m tools.v12.verdict --evaluation "$RUN/evaluation" --verification "$RUN/r13-verify" \
  --isolated "$RUN/sandbox-run/verified" --contracts "$RUN/contracts/summary.json" \
  --replay "$RUN/replay.json" --tests "$RUN/tests.xml" --previous-static "$PREVIOUS_STATIC" \
  --historical "$RUN/historical-verdict.json" --old-plan "$OLD_PLAN" --baseline-tests "$RC_TESTS" \
  --baseline-replay "$RC_REPLAY" --baseline-evaluation "$RC_EVAL" \
  --plan-only --output "$RUN/verdict"
git diff --check
git status --short --branch
```

计划只输出 JSON、合成资格验证和阻塞状态，完全没有启动器。复现中的真实历史 USAGE 仅由旧审计器读取核对；历史会话全文、验证补丁、真实 DUT、波形、标注及原授权文件均不进入反馈包。
