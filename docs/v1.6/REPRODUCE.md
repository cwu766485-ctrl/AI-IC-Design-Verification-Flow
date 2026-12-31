# AICFlow V1.6 使用与离线复核

适用版本为 V1.5 的 `012b187d40b9754f468b70886cb2f80ec4007e77` 加本轮的研究分支。复核包是这一基线上的文件覆盖包，需要原仓库的 runtime、tools 和测试依赖。下面的命令均不调用在线模型。原始授权批次已用尽，不应再启动真实对照。

## 从零运行一次探针选择

使用 Python 3.12.13、仓库测试依赖、pyslang 12.2.0、Icarus 12.0 及 bubblewrap 0.4.0。需要支持隔离用户与网络命名空间的 Linux，并让 `iverilog` 和 `vvp` 指向同一套工具。输入、输出目录分离。下例从自带 FIFO 实验得到公开输入，使用已经冻结的 48 棵小树，无需安装训练框架。模拟只使用受信任的公开材料。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v16.trace_demo --out "$RUN/demo"
cmp docs/v1.6/trace_demo.json "$RUN/demo/report.json"
printf '%s' 'A two-entry FIFO should never overwrite its front item while stalled.' > "$RUN/spec.md"
python -B aicflow active --packet "$RUN/demo/witness" --spec "$RUN/spec.md" \
  --out "$RUN/probe" --policy learned
cat "$RUN/probe/brief.txt"
```

改用 `--policy fixed` 可复核 C 组策略，另设全新输出目录。可用 `python -B aicflow focus --help` 找到 V1.5 基线。原有默认命令不变。输入扁平目录含受信的 `case.json`、公开 `bench.sv`、RTL 和可选头文件。入口重现公开测试并写入带编号的证据文本、原始检查点表、依赖位置索引和选择回执。若缺乏可展示探针，选择结果为 UNKNOWN。不能直接把未审查的完整工程目录当作已验证的仿真包。

## 先核验证据

在仓库根目录执行。公开复核可核对数值、摘要、次序与算术，无法证明远程服务和所有原始日志本身真实。原始记录与隐藏激励保留在本机受限归档中，复核包不含应用凭据、完整对话或外部项目源码副本。

```bash
set -euo pipefail
sha256sum --quiet -c docs/v1.6/SHA256SUMS
python -B docs/v1.6/bench_verify.py
python -B -m tools.v16.learning_audit --public
python -B -m tools.v16.score --public docs/v1.6/trial
python -B -m pytest -q tests
```

- R1 的官方快照、工具、已知阻塞和复现方法见 [bench.md](bench.md)。嵌套 filelist、参数、宏与展开器的单独入口见 [project.md](project.md)。
- R2 的时钟沿假设、单点干预和激励搜索见 [trace.md](trace.md)。
- R3 的全量合成与翻转实例次序重放见 [corpus.md](corpus.md)。原始训练输入和输出的独立重建见 [learning_audit.md](learning_audit.md)。跨项目的源码引用和静态交集核验见 [transfer.md](transfer.md)。

## 训练与冻结

首次拟合只使用原名训练样本。使用 scikit-learn 1.9.1、NumPy 2.5.5、CPU 单线程与 pyslang 位于同一受信 Python 环境。下列命令供独立复现实验。所有输出保留在新目录，不替换正式策略。训练回执包含实际用时，不应对新回执要求字节相同。比较策略文件本身及预测记录，若不一致则单列环境差异。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v16.corpus --out "$RUN/corpus" --jobs 4
python -B -m tools.v16.learn export "$RUN/corpus" "$RUN/export"
python -B -m tools.v16.fit_isolated "$RUN/export" "$RUN/fit"
cmp "$RUN/fit/model/policy.json" docs/v1.6/policy.json
python -B -m tools.v16.learn evaluate "$RUN/corpus" "$RUN/new_scores" --model docs/v1.6/policy.json
cmp "$RUN/new_scores/predictions.json" docs/v1.6/predictions.json
cmp "$RUN/new_scores/evaluation.json" docs/v1.6/evaluation.json
```

## 独立复现历史题及四组计量

[上游来源](trial/projects.json)固定了仓库、文件、父提交与修复提交。令 REPOS 指向公开 Git 镜像根目录，其下为 owner/repo。镜像须包含固定提交和第一父提交。只运行下列受信评价端命令即可重建输入、核对两套检查点、恢复参考修复。生成目录包含答案，绝不能挂载给求解端或输入训练器。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v16.fixtures "$REPOS" "$RUN/tasks"
cmp docs/v1.6/trial/projects.json "$RUN/tasks/export/projects.json"
python -B -m tools.v16.precheck "$RUN/tasks" 1 2 3 4 5 6
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" python -B docs/v1.6/project_verify.py "$RUN/tasks"
```

持有私有原始回执时，令 PRIVATE 指向归档根目录。以下步骤不运行模型或补丁仿真。检查器对照运行前封签、输入、提示正文、沙箱探测、模型回传的最终响应、提交文件、实际候选树、额外验证和计量事件，要求 24 个不同的会话。它只在临时副本重建提交。正式口径保留判定器的跨测试台同宽要求。另将每套结果与自身的参考位宽比较，单列敏感性结果。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v16.score --trial "$PRIVATE/check2/trial" --out "$RUN/verified"
diff -r docs/v1.6/trial "$RUN/verified"
python -B -m tools.v16.learning_audit --corpus "$PRIVATE/corpus" --train "$PRIVATE/sealed_train" \
  --fitted "$PRIVATE/fitted/model" --scored "$PRIVATE/scored" | diff -u docs/v1.6/learning_audit.json -
```

结果表中 `passed` 为冻结结论，`by_fixture` 为分位宽复核，`bound` 表示本地验证器能否应用原提交，`eligible` 表示计量及预算资格。未能绑定的回答仍按失败计入整批并保留全部成本。事件摘要与封签可核对记录一致性，不能证明外部模型的预训练过程从未见过这些公开仓库。
