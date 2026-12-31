# V1.10 使用与复核

## 从脱敏包复算

在解压目录执行。只需要 Python 3.12 标准库和 sha256sum。压缩包包含 V1.10 增量、V1.9 的四份对照台账与旧版统计代码。完整仿真依赖完整研究仓库、冻结的 Git 对象、工具链与对应输入。包内不分发被测项目、直接可用的参考补丁或本机原始日志。

```bash
set -euo pipefail
sha256sum --quiet -c docs/v1.10/SHA256SUMS
python -S -B -m tools.v110.recount
python -S -B -m tools.v110.replica.recount
python -S -B -m tools.v110.replica.diagnose
```

前三份输出分别核对初试、复验、同预算实际仿真的新增源码。包括原策略回放、项目分组、计数、并列、两档预算前缀、额外验证及逐项目剔除。摘要用于检查一致性，不能单独证明原始仿真确实发生。脱敏回执见 [receipts.json](receipts.json)。

## 仅使用公开输入提出补丁

需完整仓库、测试依赖、pyslang 12.2.0、Icarus 12.0 和支持用户命名空间的 Bubblewrap。按 [V1.5](../v1.5/REPRODUCE.md) 准备可信的 PUBLIC 包，包含扁平 RTL、可选头文件、bench.sv 与 case.json。输出必须位于原包外的新目录，含源码的内容请留在受限目录。无需模型或 API。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v110 --packet "$PUBLIC" --out "$RUN/first"
python -B -m tools.v110.replica --packet "$PUBLIC" --out "$RUN/next" --cap 192 --profile strict
cat "$RUN/next/selection.json"
```

前一条使用初试策略，后一条使用改进的可选入口。后者也支持 24 次上限。只有 UNIQUE 输出 proposal.json。UNKNOWN 和 AMBIGUOUS 均应保留。原始设计不会被修改。额外检查的输入目录 PRIVATE 与 STRESS 各含独立台架，选择前不能挂载到求解器。对严格模式可运行以下命令。

```bash
python -B aicflow check-repair --packet "$PUBLIC" --answer "$RUN/next/proposal.json" \
  --extra "$PRIVATE" --extra "$STRESS" --out "$RUN/checked.json"
```

## 冻结时间与原始回执

两个 SHA-256 清单各自对应历史提交。当前分支在封存后加固了空符号处理及 24 次提前停止，直接用当前源码比对历史清单会出现差异。复核工具按以下版本提取源文件。

| 阶段 | 固定提交 |
|---|---|
| 初试求解器及 freeze.sha256 | `7dfd0f07aa0d12060c45754c569052ccb727b555` |
| 复验求解器及 replication.sha256 | `1f265b5edd67148653978c37f298c8a6abb72963` |
| 初试选择封存 | `56a4d96` |
| 复验及注入选择封存 | `396f628` |
| 收窄范围的实验方案 / 输入 / 选择封存 | `2903c03` / `23d03c2` / `a8a2070` |

在研究仓库中，令 VAULT 指向受限归档根目录。它包含 data、notes、run 及 SHA256SUMS。只读重放原先的额外验证不会产生新候选。第二个验证器独立编译原始版及封存的补丁版本，逐项比对原记录。最后三项为事后诊断，均不改分。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
(cd "$VAULT" && sha256sum --quiet -c SHA256SUMS)
python -B -m tools.v110.replay "$VAULT"
python -B -m tools.v110.verify_evidence "$VAULT" "$RUN/check.json"
cmp "$RUN/check.json" docs/v1.10/recheck.json
python -B -m tools.v110.replica.robustness "$VAULT/data/a" "$VAULT/data/b" "$VAULT/run" "$RUN/stress.json"
cmp "$RUN/stress.json" docs/v1.10/replica/robustness.json
python -B -m tools.v110.replica.ties "$VAULT" "$RUN/ties.json"
cmp "$RUN/ties.json" docs/v1.10/replica/ties.json
python -B -m tools.v110.replica.byte_replay "$VAULT" "$RUN/bytes.json"
cmp "$RUN/bytes.json" docs/v1.10/replica/byte-replay.json
```

控制数据生成器保持冻结原文，输入文件放在临时目录。下面的检查绑定原始 Git blob、变异、划分、差分对照和预检。固定上游来源分别见 [时序注入清单](replica/mutation-sources.json) 和 [输出缺级清单](replica/phase-sources.json)。独立重建时按照文件名取各 ref 对应的 Git blob，并逐一核对 blob 哈希。不要在仓库内就地执行生成器。

```bash
STAGE=$(mktemp -d)
mkdir -p "$STAGE/inject/upstream"
cp -a "$VAULT/notes/phase" "$STAGE/phase"
cp -a "$VAULT/data/phase" "$STAGE/phase/data"
cp -a "$VAULT/data/inject" "$STAGE/inject/data"
cp "$VAULT/notes/inject"/{checks,freeze}.json "$STAGE/inject/"
cp "$VAULT/notes/inject"/{*.v,*.LICENSE,pins.json} "$STAGE/inject/upstream/"
AICFLOW_INJECTION_ROOT="$STAGE/inject" AICFLOW_PHASE_ROOT="$STAGE/phase" \
AICFLOW_INJECTION_COHORTS=docs/v1.10/cohorts.json \
python -B -m pytest -q tools/v110/injection_checks.py tools/v110/phase_checks.py
python -B -m pytest -q tests
```

## 从冻结源重新执行公开搜索

原始历史输入的提取步骤见 history_a.md 至 history_f.md。首次选题锁包含元数据及预检文件。重建的清单若不一致须单独标记，不得覆盖已有结果。以下示例仅在完整本地归档和 Git 历史可用时执行。V1.9 历史回归使用 oa、ob，旧开发和合成数据使用 dev、syn。每次使用新目录。先比较封存哈希，一旦有差异即停止。不能根据补测结果改选。

```bash
set -euo pipefail
RUN=$(mktemp -d)
k=a
python -B -m tools.v110.evaluate select "$VAULT/data/$k" "$RUN/primary" --jobs 4
cmp "$RUN/primary/seal.json" "docs/v1.10/offline/$k-seal.json"
pin=$(sha256sum "$RUN/primary/seal.json" | cut -d' ' -f1)
python -B -m tools.v110.evaluate verify "$VAULT/data/$k" "$RUN/primary" --pin "$pin" --jobs 4 > "$RUN/primary.json"
cmp "$RUN/primary.json" "docs/v1.10/offline/$k.json"
for k in a b c d e f inject phase; do
  python -B -m tools.v110.replica.evaluate select "$k" "$VAULT/data/$k" --selected "$RUN/$k" --jobs 4
  cmp "$RUN/$k/seal.json" "docs/v1.10/replica/$k-seal.json"
done
for k in a b c d e f inject phase; do
  python -B -m tools.v110.replica.evaluate verify "$k" "$VAULT/data/$k" --selected "$RUN/$k" --jobs 4 > "$RUN/$k.json"
  cmp "$RUN/$k.json" "docs/v1.10/replica/$k.json"
done
```

资源限制、编译器差异或超时可能导致搜索回执变化。本次复核重新执行的是留出和压力仿真，并逐份核对公开搜索原始回执。未将再次搜索的结果补入台账。此次实测未开展原生 Codex 比较，不能推断模型调用成本或真实会话胜率。
