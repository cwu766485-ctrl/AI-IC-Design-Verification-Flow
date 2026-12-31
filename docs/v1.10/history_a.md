# V1.10 真实 RTL 历史样本 A

本组锁定四个此前公开评估未使用的仓库，维护者账号首字母在 A–M 范围。依据上游默认分支的第一父节点历史、逐周期可观测性和独立建模可行性定向选样。选样与首轮模拟之间的清单锁定值为 `fc9acabec44524a288436caa11dabb96d49333df622600683645e4b72bd6ac18`。未运行求解器，也未根据求解结果筛选样本。四个候选都保留在 `ids.json` 和 `export/projects.json` 中。

| 项目和上游修复 | 第一父节点 | 公开、保留、压力平台检查的行为 | 父版本不匹配数 |
| --- | --- | --- | --- |
| [EttusResearch/fpga](https://github.com/EttusResearch/fpga/commit/b0f88e242bee5f96fe57f21276a95d56681470ab) | `519fb44355020172e78478c5486bbf4eab2b2515` | 读写地址在独立反压期间保持，握手后撤销有效位 | 13/69、21/128、42/272 |
| [emard/ulx3s-misc](https://github.com/emard/ulx3s-misc/commit/73cc264483ca1099735c9436e0835c66af829af7) | `ef37a45eea8e10e4f1b468a6c455d24312a72bb8` | Bresenham 线绘制完成归一化后请求第一个像素，覆盖不同方向和接收端暂停 | 21/70、45/204、90/555 |
| [aolofsson/oh](https://github.com/aolofsson/oh/commit/d246529b4b0bd0920f460a570ff6f6f6fcc2c1e3) | `cdef6141b4e0ab350b49d5cf0321cb60b5b0335b` | 双沿采样按同一边沿送出，分别改变两个半周期的使能和数据 | 44/50、109/109、255/255 |
| [MiSTer-devel/Template_MiSTer](https://github.com/MiSTer-devel/Template_MiSTer/commit/d6324f239f43d3b357ddcd82326e10533e32af6e) | `e901a9fa6548f4eb024619357b89d48be94fd9f8` | 三缓冲选取最新完整帧，覆盖无新帧、周期错位和两个帧边界同时出现 | 35/35、83/92、197/197 |

四个修复版本在隔离 Icarus 的三个测试平台上均为零不匹配，共 2,036 个检查点。各平台使用独立的确定性向量、种子和可用参数，期望值由测试模型生成。24 次控制运行均符合预期。DMA 控制使用预先就绪的地址通道，线绘制控制在完成 setup 后才观测，DDR 控制稳定上升沿数据且保留下降沿数据变化，帧缓冲控制使用低延迟模式。线绘制平台将未知像素坐标编码成显式无效值，仍检查过早像素请求。DDR 无复位输入，平台通过有效边沿预热。帧平台通过正常边界信号建立初始缓冲区编号。

标准 `tools.v16.precheck` 接纳线绘制和 DDR 两项。DMA 上游 RTL 在地址握手处写入普通日志，标准解析器返回 `unknown or unordered observation`。补充验证复用原隔离工作进程，保存 stdout 和 stderr，离线解析时仅跳过符合上游读写事务格式的日志行。三缓冲源码在标准 Slang 展开中触发 14 个 `UsedBeforeDeclared` 错误，Icarus 可直接编译和运行。两条兼容性阻塞保留在原预检日志和冻结清单中，表中相应数据只代表补充 Icarus 运行。

所有 RTL 和头文件在两个版本中均通过 `git cat-file blob` 原样提取，并核对 Git 对象 ID 和 SHA-256。平台未拷贝上游测试内容或调用上游脚本。DMA 验证地址阶段并逐组复位，未对数据和应答阶段评分。帧测试只验证帧索引的交接，未检查像素数据及 DDR 写入流程。本组是以可隔离验证的功能修复为目标的小规模定向样本。公开 Git 历史可能出现在模型训练数据中，选样过程和本地输入边界无法证明训练语料隔离。

## 复现

命令从 V1.10 仓库根目录执行，使用可运行 Icarus、`pyslang` 和 `bubblewrap` 的环境。以下 Git 命令只读取公开默认分支，仓库根路径下无需检出文件。

```sh
RUN=$(mktemp -d)
export PYTHONDONTWRITEBYTECODE=1
for repo in EttusResearch/fpga emard/ulx3s-misc aolofsson/oh MiSTer-devel/Template_MiSTer; do
  mkdir -p "$RUN/repos/${repo%/*}"
  git clone --bare --single-branch "https://github.com/$repo.git" "$RUN/repos/$repo"
done

python3 -m tools.v110.history_a "$RUN/repos" "$RUN/data"

# 预期退出码非零。日志保留所有候选的结果。
python3 -m tools.v16.precheck "$RUN/data" \
  $(python3 -c 'from tools.v110.history_a import cohort; print(*cohort())') \
  > "$RUN/precheck.log" 2>&1

python3 -m tools.v110.replay_a "$RUN/data" "$RUN/transcripts" "$RUN/history_a_checks.json"
python3 -m pytest -q tests/test_v110_history_a.py
```

首次预检在受限父进程中因 `bubblewrap` 无法建立网络命名空间而终止。以可建立该命名空间的父进程重试，模拟仍在原工作进程的只读挂载和独立命名空间内运行。复现时应区别宿主隔离故障、工具兼容性阻塞和 RTL 功能不匹配。
