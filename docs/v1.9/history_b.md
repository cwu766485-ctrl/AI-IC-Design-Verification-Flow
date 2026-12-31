# V1.9 历史缺陷 B 组预检

按维护方首字母 N 至 Z 分组，预选 4 个不同仓库的真实历史修复，每个维护方一题。以 V1.8 的 ca88dfd 为已见边界。评价方仅根据公开历史、可独立建模的功能和可复现性选取组件，未读 V1.9 求解器、未看求解结果、未调用模型。首次仿真前锁定了全部仓库、提交、首父、RTL 文件与试题顺序。组内没有换题、插入人工故障或改写上游 RTL。每题三套台架的期望值均由独立 Python 行为模型生成。

[选题记录](pin_b.txt) · [文件摘要](freeze_b.json) · [逐套结果](checks_b.json) · [同源检查](lineage_b.json)

## 样本与测试边界

| 上游历史修复 | 源文件范围 | 公开原版错误 | 隐藏原版错误 | 压力原版错误 | 修复版错误 |
|---|---|---:|---:|---:|---:|
| [pavel-demin/red-pitaya-notes](https://github.com/pavel-demin/red-pitaya-notes/commit/91e0bab57485f26b172382d61e9e852f15e0cff9) | 两个模块，106 行 | 8/60 | 27/137 | 24/287 | 0/484 |
| [suoglu/Verilog-Utilty-Modules](https://github.com/suoglu/Verilog-Utilty-Modules/commit/31c59cc09f5f5d493d56d053e1d102fa13a1b7ec) | 单模块，75 行 | 11/53 | 24/72 | 53/256 | 0/381 |
| [ridecore/ridecore](https://github.com/ridecore/ridecore/commit/200c6a663e01cb2231004bb2543e7ce8b1c92cca) | 三个模块，438 行，另有两个头文件 | 10/41 | 20/85 | 36/180 | 0/306 |
| [seldridge/verilog](https://github.com/seldridge/verilog/commit/67dc1dff85ba531d8ca8738269a7cf217e3bccd1) | 发送模块，122 行 | 78/178 | 245/512 | 573/1,361 | 0/2,051 |

首父版本在 12 套测试上全有失配。修复版本在每套测试上均为零错误。原始台架与插入观测的输出逐项一致，重复生成的公开摘要一致。每个版本的 3,222 个检查点并不构成 3,222 个独立样本。四题适用于按项目统计的组件级离线比较。不能将判据预检计为 Agent 成功。

1. 流式最大绝对值。以 8、12、17 位输入及 4、3、7 个有效样本的窗口进行检查。覆盖最负二补码、末样本决定峰值、随机空拍、输出背压、连续窗口和复位。无效输出期屏蔽数据位，仍检查两侧握手。未覆盖动态变更窗口。
2. 并串转换。按 8 位高位先出、6 位低位先出、13 位高位先出轮换配置，检查忙周期数量、每位串行数据和间歇启动。每次只在空闲发起。限定支持原有计数器足以表示末位的位宽，没有覆盖任意位宽、忙时重启或复位中断。
3. 乘法保留站。检查双写、不同单写端口、地址互换、空闲及清空。按地址独立维护操作数、目的标签、选高低位与两个有符号控制位。双写不冲突，源操作数直接有效。未验证旁路、分支误预测或完整处理器。该组件使用原宏配置，三套测试改变数据与负载长度。
4. UART 发送。每位 4、7、11 个时钟，以 8N1 帧验证单周期接受、输入随后变化、数据位、停止位、就绪与复位。上游提交也变更了接收器，本题只验证发送器。未验证接收时序、非整数分频或调试输出。

三组不同配置共用各自的行为模型，体现配置迁移，不代表新增独立项目。试题来自定向抽样。未预筛原生模型能力或候选可达性。各题均仅在组件边界检查，未运行完整上游验证平台。与 V1.8 及此前 133 份公开输入比较，并对本组四题做六次两两核查，仓库、维护方、血缘、文件及相似模块均无告警。另查此前登记的 HWE-bench 维护方以及历史文档、工具、运行代码、测试和配置，未识别已有项目重复。仍无法排除未登记移植与共享惯例。

选题前，远程仓库权限和可用性检查中有一次网络解析失败，另一个探索仓库未找到。仅历史检索时还见到依赖特定厂商 IP、语法错误、接口变动、含大量不可独立验证依赖或与功能无关的提交。上述探索没有运行求解器或仿真。正式预选的四个组件首次验证均通过，无预检淘汰。仓库源文件未在反馈包重发，许可和版权信息保留在原始 Git 版本中。

## 离线复现

在完整研究仓库下使用 Python 3.12、测试依赖、pyslang 12.2.0、Icarus Verilog 12.0 与允许用户命名空间的 bubblewrap。只在获得只读公开历史时需要网络。构建器禁用 Git 替换对象和自动联网补全，核对每个修复提交首父关系，仅读取锁定的 blob，不执行外部仓库脚本。以下使用空目录，实际运行时给每题求解器只读挂载其 public 目录。公开规格可独立使用。将本文件、生成器、上游提交、题目编号及额外测试留在评价端。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
for repo in pavel-demin/red-pitaya-notes suoglu/Verilog-Utilty-Modules ridecore/ridecore seldridge/verilog; do
  git clone --bare --single-branch "https://github.com/$repo.git" "$RUN/repos/$repo"
done
python -B -m tools.v19.history_b "$RUN/repos" "$RUN/data" "$RUN/checks_b.json"
python -B -m tools.v16.precheck "$RUN/data" ce3e3301213ae655 3910d59f5b1ed695 7ae2e3533cdcf989 b7d777ccf868a7b3
python -B - "$RUN" <<'PY'
from pathlib import Path
import sys
from tools.v19.history_b import digest, read, SEAL
base = Path(sys.argv[1])
root = base/'data'
frozen = read(Path('docs/v1.9/freeze_b.json'))
assert frozen['selection'] == SEAL
assert digest(Path('tools/v19/history_b.py')) == frozen['source']
assert digest(base/'checks_b.json') == frozen['checks']
assert {str(f.relative_to(root)):digest(f) for f in root.rglob('*') if f.is_file()} == frozen['files']
PY
python -B -m pytest -q tests/test_v19_history_b.py
```

首次生成和空目录独立重建的 54 个文件以及三套结果记录逐字节一致。21 项工具测试通过。环境变化导致摘要偏差时保留原始结果与偏差原因。
