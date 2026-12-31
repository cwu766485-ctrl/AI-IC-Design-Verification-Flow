# V1.8 使用与复核

研究基线为 V1.7 的 `917276719122488de45ede51dd0205c28dddcdb9`。反馈包包含本轮增量和离线复算所需的两项历史依赖。仅复算结果时，解压后在 AICFlow_V18 目录用 Python 3.12 执行第一组命令即可。运行求解器或全部回归需要完整仓库、测试依赖、pyslang 12.2.0、Icarus 12 和允许用户命名空间的 bubblewrap。冻结重放需要 Git 对象 `d16aa93a12697b9d511656c3cfbd33a789828392`。手工叠加文件不能产生该对象。

## 无仿真复算

```bash
set -euo pipefail
sha256sum -c docs/v1.8/SHA256SUMS
sha256sum -c docs/v1.8/freeze.sha256
python -B -m tools.v18.recount
```

复算器核验冻结代码、历史判定、入选补丁与独立验证的绑定、额外预算、血缘分组、同题两种命名，以及 JSON 与 CSV 统计。脱敏文件不含真实上游 RTL、参考补丁或主机信息。哈希可检测与已知记录的差异，无法证明历史事件本身。协议、样本和求解器一经公开，这批样本只能再用于开发回归。

## 单个受信公开包

`PUBLIC` 遵循 [V1.5 观测格式](../v1.5/REPRODUCE.md)，目录内只有 case.json、bench.sv 和清单列出的平铺 RTL 与头文件。须具有失败观测和公开期望。命令只写入新建输出目录。程序在调用者进程中解析输入，限有权处理且受信的设计。不要将任意外部代码或带未知 include 的工程直接传入。

```bash
umask 077
WORK=$(mktemp -d)
python -B aicflow structured-repair --packet "$PUBLIC" --out "$WORK/result"
cat "$WORK/result/selection.json"
```

最多一次原版仿真与 24 次编辑尝试，另有估算。仅 UNIQUE 生成 proposal.json，仍是待验证提案。UNKNOWN 表示没有公开通过的补丁，AMBIGUOUS 表示最小通过补丁不唯一。search.json 包含源码和候选，须留在受限目录。没有修改用户工程或调用真实模型。

由独立评价端对同一提案验证，额外目录各提供 bench.sv 与 case.json。不给求解器看额外激励或参考实现。

```bash
python -B aicflow check-repair --packet "$PUBLIC" --answer "$WORK/result/proposal.json" \
  --extra "$PRIVATE" --extra "$STRESS" --out "$WORK/check.json"
python -B -m pytest -q tests
```

## 从本地原始回执重验

`VAULT` 和 `V17` 分别指向本机 V1.8、V1.7 受限归档。机器路径单独交付。下列命令核验原包摘要、所有尝试、历史选择顺序、覆盖和通过判定，不启动新搜索。

```bash
(cd "$VAULT" && sha256sum --quiet -c SHA256SUMS)
python -B -m tools.v18.replay "$VAULT" "$V17"
```

## 冻结重放

先按[合成预检](holdout.md)和[历史题重建](upstream.md)分别重建两个独立数据目录，将其根目录设为 SYN 和 UPSTREAM。V161_STRESS 指向 V1.6.1 合成压力集，V17 需含 staged 和 synthetic。若只有本轮样本，可以分别重放对应组，不得声称重做了历史同源检查。

```bash
set -euo pipefail
umask 077
WORK=$(mktemp -d)
python -B -m tools.v18.cohorts "$V161_STRESS" "$V17" "$SYN" "$UPSTREAM" "$WORK/cohorts.json"
cmp "$WORK/cohorts.json" docs/v1.8/cohorts.json
python -B -m tools.v18.evaluate select "$SYN" "$WORK/synchoices" --jobs 6
python -B -m tools.v18.evaluate select "$UPSTREAM" "$WORK/upstreamchoices" --jobs 6
python -B -m tools.v18.evaluate select "$V17/synthetic" "$WORK/devchoices" --jobs 6
```

三批选择均应与[冻结摘要](offline/pins.json)一致。求解器在冻结 Git 快照中执行，排除新评价器、数据生成脚本及 V1.7 合成和上游题构建脚本。工作进程只能读取本题公开包、工具及运行依赖。verify 是独立评价端，才可读取参考实现、隐藏和压力激励。若摘要不一致，保留差异并调查环境或输入漂移，不覆盖历史数据。

```bash
verify_v18_cohort() {
    name=$1
    data=$2
    pin=$(python -c 'import json,sys; print(json.load(open("docs/v1.8/offline/pins.json"))[sys.argv[1]])' "$name")
    python -B -m tools.v18.evaluate verify "$data" "$WORK/${name}choices" --pin "$pin" > "$WORK/$name.json"
    cmp "$WORK/$name.json" "docs/v1.8/offline/$name.json"
    python -B -m tools.v18.witness "$data" "$WORK/${name}choices" "$WORK/$name.json" "$WORK/$name-witness.json"
    cmp "$WORK/$name-witness.json" "docs/v1.8/offline/$name-witness.json"
}
verify_v18_cohort syn "$SYN"
verify_v18_cohort upstream "$UPSTREAM"
verify_v18_cohort dev "$V17/synthetic"
```

逐项 CSV 中的 exact_full 仅指完整参考文本在候选池内可表达。first 在验收成功时优先记 verified，否则按参考文本的首个缺口定位。reference_lines 为空表示行数发生增删，无法直接对齐。channels 以竖线分隔一次补丁内的编辑，以加号表示多个生成器都提供同一改法。额外穷举只检查源码与参考不同、输入不超过 18 位且可独立编译的简单组合模块。
