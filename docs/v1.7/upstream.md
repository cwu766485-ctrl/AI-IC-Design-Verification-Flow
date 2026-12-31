# V1.7 跨项目历史缺陷预检

三项均为公开历史功能修复。每项的上游首父版本在公开、留出和压力测试中都失败，上游修复版都通过。这里检验的是题目和测试能否区分两个历史版本，Agent 的修复结果另计。

## 选题与冻结

以 `91772ac` 为历史边界，检查 V1.4 R3–R6、V1.5、V1.6 与 V1.6.1 的项目记录和仓库中可见的 HWE-Bench 清单，未发现本次入选的 owner 或仓库。每个 owner 只选一题，要求纯 HDL、接口行为可以独立判断、首父与修复版本都可取得，覆盖多文件设计和多处协议改动。预筛时排除了需要缺失生成头文件的设计。使用目的抽样，未做随机抽取。没有检查基础模型预训练语料，也无法排除开源代码在其他仓库中被复用。

首次仿真前，在 `tools/v17/upstream.py` 的 `SELECTION` 固定以下顺序、版本和文件列表，SHA-256 为 `ced618544f8709019c9d067bfa4b6ba86af9c04b883678f8047cf45f7ae95d88`。三题全数保留，未根据解题结果换题。Git 以首父关系复核版本，仅读清单内 blob，无需运行上游脚本。

| 顺序与公开修复 | 首父版本 | 修复版本 | 纳入范围 |
|---|---|---|---|
| 1 · [laforest/FPGADesignElements](https://github.com/laforest/FPGADesignElements/commit/dbaa474e4252979865b8c983f622d48ce06e285e) | `9df356c70f21a682d2e8805f2beda6b8a2ed4227` | `dbaa474e4252979865b8c983f622d48ce06e285e` | 8 文件、1,012 行，多模块累加器，改动集中在一个文件 |
| 2 · [jeras/sockit_owm](https://github.com/jeras/sockit_owm/commit/251115202b446f77e5ad61fe60d291cc60333a89) | `ed0095ba59e2ed36a49a47749472521a3b29c073` | `251115202b446f77e5ad61fe60d291cc60333a89` | 1 文件、327 行，1-Wire 模式切换与时序的多处改动 |
| 3 · [WangXuan95/FPGA-UART](https://github.com/WangXuan95/FPGA-UART/commit/1d934025fc183efe75b47bf00b36ccbe6de20926) | `d4937328dd9d12826dd760208ebdb39385efcc2f` | `1d934025fc183efe75b47bf00b36ccbe6de20926` | 1 文件、131 行，串行编码单行修复 |

行数按首父文件物理行统计，包含注释。三项是不同项目的局部功能演示，仅第一项需要读取多个 RTL 源文件，没有跨多个 RTL 文件的上游联合修改。不能用三题估算所有项目的复杂缺陷修复率。

## 测试构造与边界

每项从接口协议独立计算期望值，不把修复版输出录制成答案。生成器、历史元数据、后两套激励、上游修复与预检日志仅供评价端使用。求解会话只可取得首父版公开包、自然语言规格和该臂允许的公开信息。上游标识符和源注释维持原样。没有证据表明基础模型此前从未见过这些公开设计。

1. 累加器以 Python 模拟使能、暂停、清零、加载和模加，检查三个完成信号与数据。三套参数的位宽依次为 8、5、13，额外流水级为 0、1、3。包含非零初值和进位。未穷举减法、溢出标志或同时发出多个命令。
2. 1-Wire 在两个端口间切换，按时钟逐拍检查中断、模式、忙状态和下拉控制。正常与高速模式的分频数组合依次为 (4,2)、(7,3)、(3,1)。这是缩短仿真的逻辑时序测试，7.5 与 1.0 对应模块的时序表选择，分频组合没有模拟同一硬件时钟下的绝对微秒数。总线输入保持高电平，未覆盖真实器件的应答、读回数据和电气时序。
3. 串行编码按 12、17、32 位字宽构造十六进制文本，检查高位补零、前导零、分隔符、连续输入及串行采样。未知字节或停止位错误用 0x100 显式记错。未遍历全部分频系数、FIFO 深度和帧内复位情况。

公开与留出、压力激励分别生成，使用不同参数和序列，三者共享同一接口规格与检查逻辑。一个项目中的采样点高度相关，样本量按三个项目计算。首轮台架有两项错误，首先是零流水时进位输入在时刻零已初始化，事件敏感逻辑未收到首次变化，产生 X。其次是使用了 Verilog 保留字作为线名。随后改为首次事务显式驱动进位并重命名台架线网，无需修改 RTL、期望值或项目选择。真实会话开始前完成全部预检和台架冻结。

## 实测

下表各单元格为失败观测数 / 总观测数。一条观测中任一位不符即算一次失败。上游列合计三套同一项目的观测。

| 顺序 | 首父公开 | 首父留出 | 首父压力 | 上游修复三套合计 |
|---|---:|---:|---:|---:|
| 1 | 35 / 72 | 74 / 154 | 195 / 383 | 0 / 609 |
| 2 | 311 / 817 | 702 / 1,723 | 298 / 1,058 | 0 / 3,598 |
| 3 | 14 / 24 | 43 / 66 | 109 / 153 | 0 / 243 |

`tools.v16.precheck` 检查了 Icarus 隔离运行、公开观察器与原仿真对齐、两次 V1.5 摘要渲染一致，以及公开与留出两套版本区分。压力套件另用 `tools.v14r5.packet.measure` 复核两个版本并核对宽度。Python 3.12.13、pyslang 12.2.0、Icarus 12.0 环境中，从独立空目录重建一次，49 个文件和额外压力回执一致。

## 可复现命令

在仓库根运行，使用安装了仓库依赖、Icarus、bubblewrap 且支持用户命名空间的 Linux 主机。工作目录放在仓库外，生成的数据只能在评估端保管。不要把这些文件及本说明挂载给求解器。

```bash
set -euo pipefail
umask 077
R="$(mktemp -d)"
for repo in laforest/FPGADesignElements jeras/sockit_owm WangXuan95/FPGA-UART; do
  git clone --bare "https://github.com/$repo.git" "$R/repos/$repo"
done
python -B -m tools.v17.upstream "$R/repos" "$R/data" > "$R/stress.log"
python -B -m tools.v16.precheck "$R/data" 7d125cb81944635f b44e0a3a4cc11c21 c73e413e24253d6b
python -B - "$R" <<'PY'
import sys
from tools.v17.upstream import Path, digest, encoded, json, sha256, SEAL
root = Path(sys.argv[1])
folder = root / "data"
files = {str(p.relative_to(folder)): digest(p) for p in folder.rglob("*") if p.is_file()}
seal, stress = (root / "stress.log").read_text().splitlines()
assert seal == SEAL
assert sha256(encoded(files)).hexdigest() == "6aa9a361ddd1be08249dde92cd7677d43b6baf9304f7b6ac94ac49fdddae51fd"
assert sha256(encoded(json.loads(stress))).hexdigest() == "88cb4a650bce0ce267f93e933113b2ae258ffd092954659e758c8e799c637278"
PY
python -B -m pytest -q tests/test_v17_upstream.py
```

如有散列不一致需单独解释工具环境、源文件或台架差异。不得用一次上游通过代替对实际候选补丁的独立验证。
