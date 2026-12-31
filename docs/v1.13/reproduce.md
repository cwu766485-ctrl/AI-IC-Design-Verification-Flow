# V1.13 复核指南

## 从脱敏记录复算

使用 Python 3.12，在仓库根目录或解压目录执行。ZIP 可先用 `sha256sum -c --quiet SHA256SUMS` 校验。

```bash
python -B -S -m tools.v113.recount
python -B -S -m tools.v113.evidence
```

第一条从三份逐题台账复算预算、消融、逐项目留一、配对成功率和 CSV，逐字节比较快照。第二条校验推断清单、原版与维护版摘要、首次资格、来源、基线和改名检查。完整性检查通过、研究门槛失败是本轮预期输出。Git 中的 `92963db` 保存了追加验证前的选择摘要和控制组。`d0e1212` 已固定主要研究结果。压缩包未包含第三方源码、补丁明文、原始试验目录或完整 Git 历史，单用精简台账不能重新仿真，也不能独立还原所有候选字节。

如有本机封存目录，另运行以下命令。它验证推断原件及独立对照与摘要的对应关系，按每项编辑和量测核对精简台账，重新提取合成配对中的标识符映射和激励，并检查历史项目改名诊断原件的哈希。

```bash
python -B -S -m tools.v113.evidence --raw "$ARCHIVE"
```

## 仿真依赖和开发测试

使用 Linux、Python 3.12、仓库 requirements-test.txt、Icarus Verilog 和 vvp，Bubblewrap 需能创建隔离命名空间。工具版本和完整回归 XML 摘要见 [tests.json](tests.json)。反馈包仅含本版测试。

```bash
python -B -m tools.v113.freeze
python -B -m pytest -q tests/test_v113*.py
```

仓库另可执行 `python -B -m pytest -q tests`。推断清单不含夹具、来源审计和评分工具。评分版 [induction.py](../../tools/v113/frozen/induction.py.txt) 由冻结安装器单独取回。事后改名工具也保留了[首次版本](../../tools/v113/frozen/alpha.py.txt)。交付版修正编译指令保护后没有重跑历史诊断。

单题研究入口仅接收可信公开输入包，包含 case.json、bench.sv 及指定故障 RTL。输出目录必须是新目录。若判断为 UNKNOWN 或 AMBIGUOUS，不输出补丁。公开通过仍需独立验证。输出可能包含原始代码，应仅在本机保存。

```bash
umask 077
scratch=$(mktemp -d)
python -B -m tools.v113 --packet "$PUBLIC_PACKET" --out "$scratch/single" --cap 24
```

## 用已有公开镜像重建样本

准备可离线读取、保留历史的本地 Git 镜像，按 `owner/repository` 排列并保留原始 GitHub origin。两个维护者分层的固定仓库、上游版本、第一父版本、许可证记录及摘要分别见 [a 组](../../tools/v113/fixtures/a/selection.json)和 [b 组](../../tools/v113/fixtures/b/selection.json)。使用 b 组首次台架，后来的修订不参与计分。脚本会校验提交和源文件。若使用本机封存目录的 data，则可跳过重建。

```bash
set -eu
umask 077
scratch=$(mktemp -d)
DATA="$scratch/data"
mkdir "$DATA"
python -B tools/v113/fixtures/a/rebuild.py --mirrors "$MIRRORS" --data "$DATA/a"
python -B tools/v113/fixtures/b/history_b.py generate --mirror-root "$MIRRORS" \
  --out "$DATA/b" --bench-attempt 1 --checksums "$scratch/b-blobs.json"
python -B tools/v113/fixtures/topology/transfer.py generate --data "$DATA/topology"
python -B tools/v113/fixtures/topology/transfer.py verify --data "$DATA/topology"
```

## 独立复验

下面的命令逐份核对已发布回执。全量仿真需要同版本工具链。历史查重原始数据另外涉及 V1.6 至 V1.12 公开研究材料，未随包分发。包内保留全量查重结果、聚类和匹配关系，可复核范围与一致性。复验差异应单独记录，禁止把重跑当作另一份独立样本。

```bash
set -eu
umask 077
scratch=$(mktemp -d)
for action in preflight select control parity verify
do
  python -B -m tools.v113.evaluate "$action" "$DATA" "$scratch/replay" --jobs 4 --replay
done
```

选择端只读取 public。private 和 stress 是对同一公开设计生成的附加测试。首次预检会用它们验证历史父版和上游修复版，但不会将参考实现或追加测试传给选择端。自动核验只对已封存的选择运行两套追加仿真。本次没有选中项。
