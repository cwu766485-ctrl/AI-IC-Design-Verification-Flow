# V1.10 单点时序历史转移 E

三项选自不同的公开仓库及维护者，避开 V1.10 A/B/C/D、注入样本、此前发布的历史和 HWE 项目。选样时检查了默认分支第一父链和原始 HDL 差分。每项在抽取的 DUT 中只有一个有功能影响的时序改动。选样在首次模拟之前锁定，未使用求解器结果。冻结值为 `2308034024696a343fae5f872441a6f15145e50077c8a7a2791259859e5dffd5`。

| 上游修复 | 第一父节点 | 单一时序变化 | 父版本不匹配检查点 | 标准预检 |
| --- | --- | --- | --- | --- |
| [icebreaker-fpga/icebreaker-examples](https://github.com/icebreaker-fpga/icebreaker-examples/commit/8b471601008a350492410b155a5db50110945962) | `10ad9c45f06e47361d98b38ca256a2cd3fbd77f9` | 分频器使用与轮询状态机一致的上升沿采样 | 208/219、340/359、699/744、895/954 | 通过 |
| [CospanDesign/nysa-verilog](https://github.com/CospanDesign/nysa-verilog/commit/50f75a78ea1813a6ffdb5988510dbb5f4f44042e) | `defa12c9226dccc98dbc8f5194de7956c9a6d9c8` | 发送 CRC 的时序分支多保持一个周期，确保结束符前发完八个校验周期 | 7/114、11/183、18/314、23/434 | 上游日志阻塞标准解析 |
| [blackmesalabs/sump3](https://github.com/blackmesalabs/sump3/commit/e0e7e539f69dce1d24b3acda8128c0a93aa689d2) | `86c54bc40c8e28d31f1d73c2b8668a20ad9ae045` | RLE 捕获依据时间戳高位变化插入标记，而非依据 RAM 地址位宽 | 20/110、18/206、63/597、36/796 | 通过 |

表中依次给出公开、保留、压力和附加压力平台。隔离 Icarus 中三个固定版合计通过 5,030 个检查点，各父版本在每个平台均出现不匹配。24 次控制运行全部通过。轮询控制保持同步复位，SD 控制在 CRC 阶段前复位，RLE 控制令时间戳宽度等于 RAM 地址宽度。RLE 从真实串行接口进入 Arm，测试平台被动观测写使能；未直接驱动内部状态。SD 平台检查校验阶段的时长和完成信号，未取代既有 CRC 数值验证。

轮询的第一版平台让复位覆盖两个边沿，父版本出现等价外部时序。改为围绕上升沿给出合法的同步复位脉冲后，两版的初始分频相位可以从接口区分。保留初版预检日志和数据。RLE 是 995 行单文件，在合法小参数下使用内部推断 RAM，且不依赖外部 IP。其平台通过缩小未使用的视图 ROM 参数减少与本实验无关的模拟负担。

SD 两版在校验阶段都打印上游普通诊断。标准 V1.6 解析要求 stdout 全是观测记录，严格预检保持原失败。补充验证运行相同隔离工作进程，先保存原始 stdout 和 stderr，再离线跳过既定的三个诊断行格式。该样本保留在候选分母、数据和项目清单中。八份 HDL 文件都与对应 Git blob 字节相同，测试没有执行任何上游构建脚本。开源历史可能曾进入训练数据，仓库不重叠与冻结过程不能证明训练语料隔离。

## 复现

从 V1.10 根目录执行。需要 Icarus、`pyslang` 和允许建立网络及挂载命名空间的 `bubblewrap`。

```sh
RUN=$(mktemp -d)
export PYTHONDONTWRITEBYTECODE=1
for repo in icebreaker-fpga/icebreaker-examples CospanDesign/nysa-verilog blackmesalabs/sump3; do
  mkdir -p "$RUN/repos/${repo%/*}"
  git clone --bare --single-branch "https://github.com/$repo.git" "$RUN/repos/$repo"
done
python3 -m tools.v110.history_e "$RUN/repos" "$RUN/data"

# 一项预期报告诊断输出兼容性阻塞，并使预检退出码非零。
python3 -m tools.v16.precheck "$RUN/data" \
  $(python3 -c 'from tools.v110.history_e import cohort; print(*cohort())') \
  > "$RUN/precheck.log" 2>&1

mkdir "$RUN/transcripts"
python3 -m tools.v110.history_e "$RUN/repos" "$RUN/data" \
  --verify "$RUN/history_e_checks.json" --raw-dir "$RUN/transcripts"
python3 -m pytest -q tests/test_v110_history_e.py
```
