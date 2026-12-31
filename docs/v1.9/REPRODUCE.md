# V1.9 使用与复核

## 直接核对反馈包

解压后在 AICFlow_V19 目录执行。仅需 Python 3.12 标准库与 sha256sum。包含本轮增量、旧版统计函数和两个历史对照记录。完整仿真需另用本地研究仓库及冻结提交对象，压缩包不包含私有路径、第三方设计或可直接使用的参考补丁。

```bash
set -euo pipefail
sha256sum --quiet -c docs/v1.9/SHA256SUMS
sha256sum --quiet -c docs/v1.9/freeze.sha256
python -S -B -m tools.v19.recount
```

复算检查每组尝试与重复项、公开唯一选择、两套额外判定、共享缓存计数、旧版结果、参数检查、诊断和按项目统计。哈希只用于对照已知文件。脱敏记录不能单独证明历史行为、重建 RTL 或重新仿真。旧项目的完整尝试顺序须在受限归档重验。公开这些数据后，后续开发须另建独立测试集。

## 运行研究入口

在完整仓库使用测试依赖、pyslang 12.2.0、Icarus Verilog 12.0 和允许用户命名空间的 bubblewrap。按 [V1.5 观测格式](../v1.5/REPRODUCE.md) 设置 PUBLIC。只解析已审查且有权使用的本地输入。需有 case.json、bench.sv 和清单声明的平铺源码，提供能在原版触发的公开失败期望。未知 include、外部输入或任意构建脚本不应直接交给解析器。运行结果含源码和补丁，保留在受限目录。

```bash
set -euo pipefail
umask 077
WORK=$(mktemp -d)
python -B -m tools.v19 --packet "$PUBLIC" --out "$WORK/result"
cat "$WORK/result/selection.json"
```

只有 UNIQUE 才写出 proposal.json。UNKNOWN 表示没有候选通过公开测试，AMBIGUOUS 表示最少行数的候选并列。每次输出目录必须是新目录。入口不会修改原设计，未接入默认流程。独立评价端可以重复指定额外配置目录，每个只提供 bench.sv 和 case.json。核对同一补丁在各配置上的实际输出与位宽。

```bash
python -B aicflow check-repair --packet "$PUBLIC" --answer "$WORK/result/proposal.json" \
  --extra "$PRIVATE" --extra "$STRESS" --out "$WORK/checked.json"
python -B -m pytest -q tests
```

## 核对原始记录

VAULT、V18 分别指向 V1.9 和 V1.8 受限归档。前者含 a、b、各组 choices 目录、补测、预检失败记录和原始测试回执。后者保留既有 upstream、synthetic 和旧版选择记录。复核无需新的模型或搜索。SHA256SUMS 本身的摘要见 [测试回执](receipts.json)。

```bash
set -euo pipefail
(cd "$VAULT" && sha256sum --quiet -c SHA256SUMS)
python -B -m tools.v19.replay "$VAULT" "$V18"
python -B -m tools.v19.reach "$VAULT/a" "$VAULT/b" "$VAULT" | cmp - docs/v1.9/offline/reach.json
```

## 冻结重放

在含 Git 对象 `f1faa5ab3e1b45c721764aad86b031477c8c95d3` 的研究仓库进行。分别按 [A](history_a.md) 和 [B](history_b.md) 重建两个目录，令 DATA_A 和 DATA_B 指向它们各自的 data。V18 如上，V17 指向含 staged 和 synthetic 的 V1.7 归档，V161_STRESS 指向 V1.6.1 压力集。若无法取得旧归档，可以重放新项目组，缺失的历史同源检查须单列。不要把上游历史、额外台架或评估工具交给求解器。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v19.cohorts "$V161_STRESS" "$V17" "$V18" "$DATA_A" "$DATA_B" "$RUN/cohorts.json"
cmp "$RUN/cohorts.json" docs/v1.9/cohorts.json
declare -A data=([a]="$DATA_A" [b]="$DATA_B" [dev]="$V18/upstream" [syn]="$V18/synthetic")
for g in a b dev syn; do
  python -B -m tools.v19.evaluate select "${data[$g]}" "$RUN/${g}choices" --jobs 5
done
for g in a b dev syn; do
  pin=$(python -c 'import json,sys;print(json.load(open("docs/v1.9/offline/pins.json"))[sys.argv[1]])' "$g")
  python -B -m tools.v19.evaluate verify "${data[$g]}" "$RUN/${g}choices" --pin "$pin" --jobs 5 > "$RUN/$g.json"
  cmp "$RUN/$g.json" "docs/v1.9/offline/$g.json"
done
```

只接受原来封存的摘要。如有漂移，保留差异并检查依赖、Git archive、输入目录和可用仿真环境。下列操作仅供事后复演。生成清单会再观测原版七次，补充配置会对三版各做 68 次独立仿真。两项均不改选补丁。

```bash
python -B -m tools.v19.inventory "$DATA_A" "$DATA_B" "$RUN" "$RUN/inventory" > "$RUN/inventory.json"
cmp "$RUN/inventory.json" docs/v1.9/offline/inventory.json
python -B -m tools.v19.robustness "$DATA_B/3910d59f5b1ed695" "$RUN/bchoices" "$RUN/sweep"
cmp "$RUN/sweep/summary.json" docs/v1.9/offline/configurations.json
```
