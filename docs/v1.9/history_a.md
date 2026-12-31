# V1.9 A 组独立历史缺陷预检

## 入选与边界

按维护方首字符 A 至 M 分工。先检查 V1.7、V1.8 的历史工程清单，V1.6 HWE-bench 的六个仓库和更早公开报告。再按真实历史提交、可还原首父、可独立构造接口判据和可取得必要源文件定向选取。未接触本轮求解器，未按解题结果选样。冻结前排除了以往用过的 ben-marshall/uart、上游注明来自已见 Alex Forencich 的 IObundle 仲裁和存储模块、需要运行上游生成器才能获得接口的组件，以及无法取得源码或无法构成独立接口判断的线索。三项都保留上游原始文件，没有注入故障、删改模块或运行上游构建脚本。

[选择记录](selection_a.txt)在第一次仿真前锁定，SHA-256 为 `ef8295bfc80e564423203db73150297fc1ff415c02880da25a267c9cd502947b`。A 组三个仓库所有者均未出现在既往评价清单内。Arlet 的公开裸仓库在 V1.8 选题期间曾被缓存，未作为 V1.8 题目。这里从该缓存做独立克隆，没有复用先前的任何任务、测试或评分。入选项目相对既往实测集是新的，不排除此前有人读过开放源码、存在共同上游或训练语料中有相似实现。

| 历史修复 | 首父 | 原始范围 |
|---|---|---|
| [analogdevicesinc/hdl](https://github.com/analogdevicesinc/hdl/commit/15e9c65c834118a003ee5795572bb8a35dea55e8) | db94628cc604c56bf456cf19e9847f67b7500bf2 | 通用脉冲发生器，105 行 |
| [efabless/EF_TMR32](https://github.com/efabless/EF_TMR32/commit/9b9c9c3e6761670a6609e21bda16bbef90624958) | a12e9a0a666f2e136ab8cc4b96d03f5fa3bf45f4 | 计时器，241 行与两份共 275 行的包含文件，展开后含边沿检测器 |
| [Arlet/verilog-6502](https://github.com/Arlet/verilog-6502/commit/a11631082b20e8a0746cd5cc4ae8bbe68bff79c4) | ae653ab68868ba9454a05aa571a8c6c5c6aea418 | 6502 CPU 与 ALU，两个设计文件 1,333 行 |

三项均为组件级或内核级仿真，不代表整仓系统回归。每个项目只算一题，三套激励共享功能规范。真实修复均在被编译的单个源文件中，计时器的预展开副本未重复编译。不能将多文件设计视为实测的跨文件补丁。各版本原始许可及版权信息见提交所列源码，本包不再分发上游设计文件。

## 固定判据

* 脉冲产生器按零值规约、分阶段配置和自由递减计数建立独立的周期级模型。公开、留出、压力的复位周期分别为 5、0、11，脉宽分别为 2、1、4。检查运行期写零、更新延迟、复位和再配置后的脉冲及完整计数。
* 计时器按上行、下行、双向计数及事件驱动的双路 PWM 建立状态模型。三套预分频寄存器宽度为 4、9、12，重载值为 7、13、15，故障清除密钥对各异。观测计数、比较、超时与两路输出，覆盖重新启动、使能、反相、故障锁存与解锁。只测周期模式、预分频值为零、无死区插入，不覆盖所有配置。
* CPU 由自编的短程序生成目标地址与数据序列，检查同步存储器首个到第 N 个已接受的 0x42 页写事务。每套分别观测 16、26、48 项。按独立种子插入一至三周期暂停，将返回数据保存在存储器端，允许暂停时外部输入变化。未观察到的项按无效记录计错。只验收所列事务序列，不检验其他页、多余写入、完整指令集或每周期地址等价。V1.6 观察器在 6,000 条依赖边处截断，此限制保留。

| 项目 | 公开首父失配 | 留出首父失配 | 压力首父失配 | 上游修复三套合计失配 |
|---|---:|---:|---:|---:|
| 脉冲产生器 | 56/62 | 105/105 | 102/214 | 0/381 |
| 定时器 | 67/96 | 129/183 | 202/288 | 0/567 |
| CPU | 16/16 | 26/26 | 48/48 | 0/90 |

合计每版 1,038 个观测。九套均能区分首父与修复。另作[十二次负控制](history_a_controls.json)，在三个程序上分别撤除暂停、保留暂停但维持总线数据。两种条件下首父和修复版都通过，支持故障与暂停及数据变化有关。负控制不计入题数。预检通过仅表明题目具备区分能力。

**预检修正记录** 初版计时器 Python 预期把两个 PWM 输出的打包位序写反，模式切换时台架也未清除先前通道的激励。初版上游修复分别错 28/96、58/183 和 92/288。修正输出位序并在新模式开始前初始化通道和控制输入。三个固定项目、两版 RTL 及随机种子都未改变。修正后另在空目录重建，41 个文件及压力回执均逐字节相同。独立测试全部 20 项通过。

## 复核

使用仓库指定 Python 依赖、Icarus 12 与可执行断网仿真的 bubblewrap。完整克隆较大，示例按提交获取两代历史，保留首父判定。上游的历史分支若已不可取，须从同一仓库受信归档恢复对象，不能替换提交。下列命令从研究仓库根目录执行，目录必须为新目录。

```bash
set -euo pipefail
umask 077
A=$(mktemp -d)
export A
python -B - <<'PY'
from tools.v19.history_a import cohort, Path, subprocess
import os
for p in cohort().values():
    repo=Path(os.environ['A'])/'repos'/p['repo']
    subprocess.run(['git','init','--bare','-q',str(repo)],check=True)
    subprocess.run(['git','-C',str(repo),'fetch','--depth=2','--no-tags',
                    'https://github.com/'+p['repo']+'.git',p['fix']],check=True)
PY
python -B -m tools.v19.history_a "$A/repos" "$A/data" > "$A/stress.log"
python -B -m tools.v16.precheck "$A/data" 1964c2fb19294a6e aa3fdbcf95350e71 dffe274355a27564
python -B - <<'PY'
import os
from tools.v19.history_a import Path, cpu_controls, read, digest, encoded, json, sha256
d=Path(os.environ['A'])/'data'
freeze=read(Path('docs/v1.9/history_a_freeze.json'))
assert digest(Path('tools/v19/history_a.py'))==freeze['source']
assert {str(f.relative_to(d)):digest(f) for f in d.rglob('*') if f.is_file()}==freeze['files']
pin,pressure=(d.parent/'stress.log').read_text().splitlines()
assert pin==freeze['selection']
assert sha256(encoded(json.loads(pressure))).hexdigest()==freeze['stress']
assert sha256(encoded(cpu_controls(d))).hexdigest()==freeze['controls']
PY
python -B -m pytest -q tests/test_v19_history_a.py
```
