# V1.10 单时钟历史复验 C

本组在首次模拟前锁定三个不同维护者的公开 RTL 项目。筛选依据是默认分支第一父链中的实际修复、单一源时钟和可从模块接口构建的逐边沿期望值。核对了此前发布的仓库、维护者和 V1.10 首批八项。未使用求解器结果。冻结清单的 SHA-256 为 `0f58a43b943aa6e40c2ce50ae0729dc4b8f338c939debd614eb494857a889bce`。三项都保留在 `ids.json` 和 `export/projects.json` 中。

| 上游项目及修复 | 第一父节点 | 检查行为 | 父版本不匹配数 | 标准预检 |
| --- | --- | --- | --- | --- |
| [jotego/jt5205](https://github.com/jotego/jt5205/commit/13f39f656663a6e2d33bd9bb1953d71980f69a3e) | `70052a3f6b2d5c1086866afe963329343180d52c` | 单时钟使能分频的半周期与整周期脉冲和当前计数对齐 | 27/465、44/702、64/909 | 通过 |
| [gdevic/A-Z80](https://github.com/gdevic/A-Z80/commit/c6839bc93ed56be8abcf6341b766f309b75a2da5) | `07de80b7cbd101a6504cdc690193e374ff1c54c1` | 普通 I/O 读写的等待采样窗口，覆盖同一源时钟的两个边沿、暂停及复位 | 48/204、170/502、308/892 | 通过 |
| [beaglewire/BeagleWire](https://github.com/beaglewire/BeagleWire/commit/c28e8ad88043b367bc51cf21d3c927028232a936) | `c533b5a8ff49b6881e6407b30672d3f364659ebf` | UART 在起始位的波特使能边沿锁存输入，覆盖有效输入切换、数据位、校验与停止位 | 未执行 | 两个版本的源码均有 ANSI 输出重复声明 |

两项通过标准预检的样本在公开、保留、压力平台上合计执行 3,674 个固定版检查点，零不匹配。父版本在各平台均出现不匹配。12 次控制运行也符合预期。分频控制禁用所有计数步进，I/O 控制保留正常请求并单独验证总线选通、读写和停止周期。I/O 平台首轮期望值未考虑复位后的内部取指启动周期。修正后保留复位观测，跳过复位解除后的两个源时钟周期，同时保留首轮日志与检查结果。任何上游 RTL 内容都保持原字节。

第三项的原版和修复版都有相同的 ANSI 输出端口重复声明。标准预检的 Icarus 和独立隔离的 Verilator 均报出该错误。隔离的 VCS 尝试未取得许可证。该项的三个平台和修复版仍完整存在，未将编译失败当作功能复现。该仓库当前根目录提供 GPL 文本，所选历史提交的 README 也标明项目为开源。I/O 样本的仓库 README 声明 GPL 2.0，生成的历史源文件同时保留 Quartus 工具头部声明。数据包采用本地 Git 读取，发布复验时使用提交地址和抽取脚本。

三个项目的测试平台均由接口行为建模，没有复用仓库自带平台。分频器平台只验证数字时序使能，未实例化声音或波形生成路径。I/O 平台聚焦普通 I/O，未对 CPU 指令执行和中断做评分。UART 场景保持冻结，既有工具无法提供功能测量。本样本是小规模定向复验。公开 Git 历史可能已进入训练数据，仓库和维护者互斥无法证明模型训练资料隔离。

## 复现

请从 V1.10 根目录执行。需要 Icarus、Python `pyslang` 和支持创建隔离命名空间的 `bubblewrap`。分频项目的本地 Git 缓存来自 A 批次的候选历史扫描记录，该仓库在 A 批次未测试。其余两项通过只读公开 GitHub 克隆取得。复现可对三项统一使用干净的公开克隆。

```sh
RUN=$(mktemp -d)
export PYTHONDONTWRITEBYTECODE=1
for repo in jotego/jt5205 gdevic/A-Z80 beaglewire/BeagleWire; do
  mkdir -p "$RUN/repos/${repo%/*}"
  git clone --bare --single-branch "https://github.com/$repo.git" "$RUN/repos/$repo"
done

python3 -m tools.v110.history_c "$RUN/repos" "$RUN/data"

# 两个候选通过。冻结的第三项使进程以非零状态退出。
python3 -m tools.v16.precheck "$RUN/data" \
  $(python3 -c 'from tools.v110.history_c import cohort; print(*cohort())') \
  > "$RUN/precheck.log" 2>&1

# 结果先写入 JSON，再因第三项兼容性阻塞报非零状态。
python3 -m tools.v110.history_c "$RUN/repos" "$RUN/data" --verify "$RUN/history_c_checks.json"
python3 -m pytest -q tests/test_v110_history_c.py
```

Git 抽取首先校验修复提交在默认分支的第一父链并检查直接第一父关系，再用 `git cat-file blob REV:PATH` 写入原始字节。已对六份 RTL 按 Git 对象 ID 和 SHA-256 交叉校验。测试执行在只读输入挂载的 Icarus 工作进程中，未执行上游脚本。
