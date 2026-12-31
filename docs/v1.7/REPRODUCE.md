# 使用与复核

基线为 V1.6.1 的 `91772ac`。需要 Python 3.12、仓库测试依赖、pyslang 12.2、Icarus 12 以及允许 bubblewrap 用户和网络命名空间的 Linux 环境。工具版本与程序摘要见[测试回执](receipts.json)。以下命令在研究工作树根目录执行，不联系模型服务。只处理有权使用的可信 RTL 与测试台。旧的 9 次真实会话额度已用完。

## 本地使用

`PUBLIC` 是只包含清单 case.json、bench.sv 和清单所列 RTL、头文件的目录，遵循 [V1.5 观测约定](../v1.5/REPRODUCE.md)。`SPEC` 为公开规格。一次仿真产生 brief.txt、trace.tsv 和 selection.json。单独的离线搜索在原版之外至多再尝试 24 次编辑。72 只作诊断。两种搜索都超出了真实实验臂的两次仿真预算。

```bash
set -euo pipefail
umask 077
OUT=$(mktemp -d)
python -B aicflow complex-repair --packet "$PUBLIC" --spec "$SPEC" --out "$OUT/evidence"
python -B aicflow complex-repair --packet "$PUBLIC" --spec "$SPEC" --out "$OUT/search" --search 24
```

仅在最小通过补丁唯一时写出 proposal.json。任何提案都需要由独立评价端验证。下面的命令使用两套新测试，每套包含自己的 bench.sv 和 case.json。保持它们对求解者不可见。

```bash
python -B aicflow check-repair --packet "$PUBLIC" --answer "$OUT/search/proposal.json" \
  --extra "$PRIVATE" --extra "$STRESS" --out "$OUT/check.json"
```

## 复算脱敏结果

```bash
sha256sum -c docs/v1.7/freeze.sha256
sha256sum -c docs/v1.7/SHA256SUMS
python -B -m tools.v17.recount
python -B -m pytest -q tests
```

公开复核检查试题与协议绑定、逐题分母、两种预算、族级统计、第三套测试结果、会话计量和 CSV。公开哈希能检测与已知版本的差异，无法独立证明历史事件真实性。反馈包是以基线为依赖的增量文件。直接在本机研究分支上使用最方便。若在其他机器上复算，需把包内文件叠加到相同基线。重新执行冻结求解器还需 Git 对象 `4c0cff3`。

## 重建离线试验

[合成集生成步骤](holdout.md)保留严格的可区分性失败。[新开源题步骤](upstream.md)给出公开仓库与固定提交。重建时先验证两份清单和三个版本的刺激，再开始求解。若可取得历史开发归档，`OLD` 指向含 history、external、stress 的 V1.6.1 评价根，`V16` 指向六道 V1.6 历史题的评价根，`SYN`、`UPSTREAM` 分别指向已预检的两个新数据目录。开发资料仅用于分区筛查和开发回归。

```bash
WORK=$(mktemp -d)
python -B -m tools.v17.cohorts "$OLD" "$V16" "$SYN" "$UPSTREAM" "$WORK/staged"
cmp "$WORK/staged/audit.json" docs/v1.7/cohorts.json
python -B -m tools.v17.evaluate select "$SYN" "$WORK/synchoices" --jobs 5
python -B -m tools.v17.evaluate select "$WORK/staged/live" "$WORK/livechoices" --jobs 5
python -B -m tools.v17.evaluate select "$WORK/staged/dev" "$WORK/devchoices" --jobs 5
```

每个选择摘要必须与 [pins.json](offline/pins.json) 匹配。生成时由协调器在无网络环境中仅挂载单个公开包与封存代码。原版以及完全相同的变体仿真在组间共享，每组的候选预算分别计算。若只复现合成集，运行对应一条 select，再运行以下的 syn 核验。缺少历史样本时不能声称重做了完整同源审查。

```bash
check_cohort() {
    name=$1
    data=$2
    shift 2
    pin=$(python -c 'import json,sys; print(json.load(open("docs/v1.7/offline/pins.json"))[sys.argv[1]])' "$name")
    python -B -m tools.v17.evaluate verify "$data" "$WORK/${name}choices" --pin "$pin" "$@" > "$WORK/$name.json"
    cmp "$WORK/$name.json" "docs/v1.7/offline/$name.json"
    python -B -m tools.v17.stats "$WORK/$name.json" "docs/v1.7/offline/$name-map.json" > "$WORK/$name-summary.json"
    cmp "$WORK/$name-summary.json" "docs/v1.7/offline/$name-summary.json"
}
check_cohort syn "$SYN"
check_cohort live "$WORK/staged/live"
check_cohort dev "$WORK/staged/dev" --development
python -B -m tools.v17.attribution "$SYN" "$WORK/synchoices" "$WORK/syn.json" > "$WORK/attribution.json"
cmp "$WORK/attribution.json" docs/v1.7/offline/attribution.json
python -B -m tools.v17.leafcheck "$SYN" "$WORK/synchoices" "$WORK/syn.json" > "$WORK/syn-leaf.json"
cmp "$WORK/syn-leaf.json" docs/v1.7/offline/syn-leaf.json
```

## 在保有原始回执的主机复核

`VAULT` 指向本机受限归档。原始事件、命令行、答卷、RTL 和私有目录均不进入反馈包。下列步骤重建原始会话的脱敏导出，再用登记过的第三夹具检查同一份候选，无需新的 Codex 登录或会话。

```bash
(cd "$VAULT" && sha256sum --quiet -c SHA256SUMS)
python -B -m tools.v17.frozen "$VAULT/synthetic" "$VAULT/staged" "$VAULT" docs/v1.7/offline/pins.json
TRIAL="$VAULT/staged/live/trial"
CHECK=$(mktemp -d)
python -B -m tools.v17.score --trial "$TRIAL" --out "$CHECK/export"
for f in "$CHECK"/export/*; do cmp "$f" "docs/v1.7/trial/$(basename "$f")"; done
python -B -m tools.v17.timing "$TRIAL" > "$CHECK/timing.json"
cmp "$CHECK/timing.json" docs/v1.7/trial/timing.json
pin=$(python -c 'import json; print(json.load(open("docs/v1.7/cohorts.json"))["stress"])')
python -B -m tools.v17.holdcheck "$TRIAL" "$VAULT/staged/extra" "$pin" > "$CHECK/holdcheck.json"
cmp "$CHECK/holdcheck.json" docs/v1.7/trial/holdcheck.json
```
