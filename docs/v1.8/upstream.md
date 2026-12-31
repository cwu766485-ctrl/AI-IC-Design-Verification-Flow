# V1.8 外部项目离线预检

## 取样与隔离

选取三个不同维护方的公开历史功能修复，每个仓库一题，人工注入为零。选题依据为数字 RTL、接口行为可独立计算、源文件及首父提交可取得、无需运行上游脚本或加载厂商 IP。要求至少有一个多文件设计和一项多处行为修改。按可复现性定向选题，没有随机抽取。三题在首次仿真前固定，未依据任何求解结果替换。

以 `917276719122488de45ede51dd0205c28dddcdb9` 为已见边界，核查 V1.4 R3–6、V1.5、HWE-Bench 所列项目、V1.6、V1.6.1 和 V1.7 的资料。对 `docs tools tests runtime configs` 做不区分大小写的维护方、仓库或专有模块标识检索，未找到本次入选项目的记录。该核查不能排除未登记的代码移植、相同设计模式或基础模型见过公开源码。短小的寄存器和流水线实现很常见，不能将维护方独立等同于新结构族。

选题顺序、首父、修复提交和文件范围在 `tools/v18/upstream.py` 的 `SELECTION` 固定。SHA-256 为 `5af09645559bab1d0ecdb42f87e68e82e9ff6f6647521868765c9624871da1a4`。源修复位置由首父与修复版在清单内的差异唯一确定。读取时检查首父关系，禁用 Git 替换对象和自动联网补全，仅读取指定 blob。代码、映射、留出与压力激励、历史修复、预检记录均仅供评价端。对照会话原则上仅可见首父公开包、公开规格和本臂获准的公开证据。

| 顺序与历史提交 | 首父版本 | 上游修复 | 范围 |
|---|---|---|---|
| 1 · [AngeloJacobo/RISC-V](https://github.com/AngeloJacobo/RISC-V/commit/93d71ce46bd47c420b5d20f173617658b7361d4c) | `cfb47181a22cd577943f35fb0d3b2a20121f0023` | `93d71ce46bd47c420b5d20f173617658b7361d4c` | 1 个 RTL 文件，63 行，多个数据通道的对齐与扩展 |
| 2 · [bespoke-silicon-group/basejump_stl](https://github.com/bespoke-silicon-group/basejump_stl/commit/30eb66483cb03d4f33398fcd06346564a6b748e3) | `4b245a625781248c7d25aa27fc404ac4c3fc59c0` | `30eb66483cb03d4f33398fcd06346564a6b748e3` | 2 个 RTL 文件，76 行，另有 84 行头文件，含模块间参数传递 |
| 3 · [pConst/basic_verilog](https://github.com/pConst/basic_verilog/commit/0b8a79347864829e94dd4428816c7477a67c9a49) | `2713e374c1be18a06d24218ef060da704e77240f` | `0b8a79347864829e94dd4428816c7477a67c9a49` | 1 个 RTL 文件，55 行，带使能的延迟链 |

上游许可见各仓库同版本，分别标示 MIT、Solderpad Hardware License 0.51、CC BY-SA 4.0。按原版计算文件物理行数，含注释和空行。这三处都是组件级摘录，均只涉及一个文件的上游修改。不能外推到大型 SoC、联合多文件改写或其他类型的复杂故障。

## 接口判据

三套台架以独立编写的 Python 行为模型求期望值。每个检查点对比完整观测，任一位错误记一次。台架不读取上游输出制作期望值。每个项目内三套共享同一判据，不能拆成不同项目计入样本量。

1. 内存级从小端序的字节串按地址与宽度切片，依据符号模式扩展，独立构造移位的整字写数据、字节掩码和写使能。每套覆盖全部合法对齐偏移。固定三套随机种子，轮数依次为 2、5、9。未覆盖非对齐异常、总线响应及全核流水线控制。
2. 带旁路的同步寄存器在时钟沿之前和之后采样，位宽依次为 7、13、29，三种非零复位值各异。覆盖暂停、旁路、使能与复位同拍，以及复位后关使能读回。未验证硬宏替换和物理时序。
3. 延迟链以启用时推进的队列计算结果，长度依次为 3、2、11。覆盖脉冲、同步清零、随机使能和保持，不验证长度小于 2 的配置。

| 项目 | 首父公开失败 / 总计 | 首父留出失败 / 总计 | 首父压力失败 / 总计 | 修复版三套失败 / 总计 |
|---|---:|---:|---:|---:|
| 1 | 22 / 40 | 54 / 100 | 96 / 180 | 0 / 320 |
| 2 | 21 / 56 | 33 / 106 | 50 / 226 | 0 / 388 |
| 3 | 21 / 48 | 35 / 91 | 52 / 213 | 0 / 352 |

全部九套首父失败、上游通过，未修改任一版 RTL。V1.6 预检同时复核观察器与原始输出一致、V1.5 摘要连续两次渲染一致。另用相同的隔离 Icarus 测量接口复核压力激励与位宽。首次预检三项均通过，在新目录独立重建时，39 个文件和额外压力回执逐字节一致。这里验证的是试题判据的有效性，不能作为 Agent 已修复缺陷的证据。

## 重建与校验

使用 Python 3.12.13、pyslang 12.2.0、Icarus 12.0、bubblewrap 和仓库测试依赖。在仓库根运行，数据目录位于仓库外。GitHub 仅在首次取得公开裸仓库时使用，仿真在独立命名空间运行。

```bash
set -euo pipefail
umask 077
R="$(mktemp -d)"
for repo in AngeloJacobo/RISC-V bespoke-silicon-group/basejump_stl pConst/basic_verilog; do
  git clone --bare "https://github.com/$repo.git" "$R/repos/$repo"
done
python -B -m tools.v18.upstream "$R/repos" "$R/data" > "$R/stress.log"
python -B -m tools.v16.precheck "$R/data" 8daf8c629d7b9f99 97f0ae77a9445717 d22c7249046e987d
python -B - "$R" <<'PY'
import sys
from pathlib import Path
from tools.v18.upstream import SEAL, encoded, digest, sha256, json
root = Path(sys.argv[1])
folder = root / "data"
files = {str(p.relative_to(folder)): digest(p) for p in folder.rglob("*") if p.is_file()}
seal, stress = (root / "stress.log").read_text().splitlines()
assert seal == SEAL
assert sha256(encoded(files)).hexdigest() == "1fef059fedb25785414c299f5bc21b4084a0fe5b4475f0943937a1ada457a847"
assert sha256(encoded(json.loads(stress))).hexdigest() == "196f2ff777de23dbde1e836e7c834e7d6d38912432a25313d75788e9bdb50066"
PY
python -B -m pytest -q tests/test_v18_upstream.py
```

机器可读映射 `data/export/projects.json` 的 SHA-256 为 `59989cd43b95a12812c22a4e0153e7f2c5149ea81adfe7908d952d37c231c6c0`。每题 `kind=natural`，台架由评测方编写，未执行上游完整测试集。若工具或版本引起摘要变化，应定位差异并保留失败记录。
