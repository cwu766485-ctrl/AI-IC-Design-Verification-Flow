# 复算与复验

## 从脱敏台账复算

在反馈包解压根目录或独立研究分支根目录执行。复算仅需 Python 3.12 标准库。反馈包可先运行 `sha256sum -c SHA256SUMS` 检查文件完整性。

```bash
python -B -m tools.v112.recount
python -B -m tools.v112.diagnostics
```

第一条命令检查两次冻结的推断文件、项目和配对范围、Git blob 摘要、三套台架资格、两档预算前缀、试验并集、补丁选择、并列证明及追加验证回执，重新计算 [summary.json](summary.json) 和 [cases.csv](cases.csv) 并逐字节对比。第二条核对独立基线、候选来源和首次阻塞计零的结果。命令默认只读，缺少任一批复现实验台账都会报错。

精简台账省略逐次源码修改和原始观测，不能仅凭反馈包独立恢复全部原始字节。保有本机封存输出时可额外执行以下命令，对每份原始决策检查 SHA-256，并验证编辑摘要、尝试和公开结果到台账的映射。

```bash
python -B -m tools.v112.diagnostics --raw "$archive/run"
```

[清单](inventory.json)记录了本次本机核验。第二批 9 个仓库再次检查了锁定 tip 的首父链、父版本、修复版本和相关 blob。全新输入可按[重建说明](../../tools/v112/fixtures/README.md)从已有公开镜像再生成。镜像不随包分发。各组生成器会校验冻结的文件全集。原始历史血缘查重还需要 V1.6 至 V1.11 各版的公开研究语料，反馈包仅提供查重代码和结果回执。

## 单题演示

实测工具版本见 [tests.json](tests.json)。运行仿真需要 Linux、Python 3.12、仓库测试依赖、Icarus Verilog 12.0、vvp 和允许隔离命名空间的 Bubblewrap。只使用可信公开输入。以下示例从 V1.11 已见的合成设计重新构造开发组，在一个新目录中演示 V1.12 的两处联合改写。

```bash
umask 077
scratch=$(mktemp -d)
cp tools/v111/fixtures/transfer/transfer.py "$scratch/"
python -B "$scratch/transfer.py" freeze
cmp "$scratch/freeze.json" tools/v111/fixtures/transfer/freeze.json
python -B -m tools.v112 --packet "$scratch/data/f5f03b1ee2985786/public" \
  --out "$scratch/selected" --cap 24
```

该例中，能量和校验位原来取自不同周期。候选将两个输出改为读取同一个中间级。实测返回 UNIQUE，24 次候选尝试与一次原版观测。单题入口使用交付版工程修正，可选 `--replication` 启用探索性结构生成器。输出只代表公开仿真结论。若为 UNKNOWN、AMBIGUOUS 或分析错误，不生成补丁。search.json 可能含源码，应留在本机。

## 复验冻结版本

下列命令在上述开发组实测通过。依次比较预检、封存选择和额外验证，`--replay` 按原始清单取文件并比较既有回执，不会覆盖历史台账。用全新的输出目录。首轮和第二轮分别读取 [solver.json](solver.json) 和 [solver-r2.json](solver-r2.json)。两个修正过的文件由 [snapshot.py](../../tools/v112/snapshot.py) 校验交付摘要和归档摘要后恢复评分时的字节。

```bash
for action in preflight select verify
do
  python -B -m tools.v112.evaluate "$action" development \
    "$scratch/data" "$scratch/replay" --jobs 4 --replay || exit 1
done
```

若从镜像重建全新组，可替换 development 为 a、b、challenge、topology、ra 或 rb，输入换成对应组根目录，输出按组分开。复验必须使用原始工具链和固定输入，任何差异均应单独记录。禁止基于复验结果在同一批项目上优化后重新申报。组别前缀 a、b 是维护者分层，和实验臂 A、B 不同。

## 工程回归

```bash
python -B -m pytest -q tests/test_v112*.py
```

完整仓库另执行 `python -B -m pytest -q tests`。反馈包包含本版测试、推断依赖、数据重建代码和回执，不含早期各版的完整测试集。原始回归 XML 含本机信息，仅保留其摘要和计数。
