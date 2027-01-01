# V2.5–V2.9 FIFO 验证路线执行记录

从 AICFlow V2.4 工程收口提交 697b123 继续。实施由 GPT-6.3 Astra Ultra 规划、GPT-6.2 Sol medium 执行。合成开发变体、公开计划和独立评分均分开保存。

## V2.5 自动生成验证场景

入口读取 SystemVerilog 和显式公开接口契约，通过 pyslang 核验顶层、端口方向和位宽、存储深度、时钟及复位结构。内部读写指针及占用量可以绑定到 RTL 信号。空满策略、旁路行为和信号业务角色来自公开契约，遇到不支持的结构或歧义返回明确状态。

当前支持单时钟、上升沿、同步高电平复位、show-ahead 的扁平 FIFO。深度支持 2–256，数据宽度支持 1–64，含非二次幂深度。空时同拍读写可选旁路或只写入，满时可选置换或只读出。Python 队列生成预期值和覆盖义务，自动生成的 SystemVerilog 台架在上升沿前采样。占用量、指针和复位复用 V2.4 语义 Checker。

自动计划包含 12 个 FIFO 状态与 Push/Pop 交叉、空满边界策略、载荷顺序、指针回卷和有待处理事务时复位，深度 3 另列非二次幂回卷，共 18 项。计划、源文件哈希、编译、仿真和覆盖状态分别记录。

## V2.6 验证引导修复

修复器首先运行公开计划。失败后只提交公开契约、RTL 和有界首失配证据给模型，后续补丁重新跑公开检查。模型、Token 或工具预算耗尽会有独立状态。只有展开、编译、仿真和覆盖全部通过的候选才封存。独立评分使用另一个入口并核验候选哈希，修复器不读取该评分结果。

实际修复对象是 3 深度 FIFO 的合成读指针回卷故障。公开检查首个失配在第 6 周期，预期读指针为 2，实际为 0。Sol 用一次调用修正比较边界，输入 13,799、输出 336 token，公开复验通过。封存件用另写的 SystemVerilog 记分板独立评分，Icarus 和 VCS 均通过。首次封存时的公开计划有 17 项义务。后续增加非二次幂回卷义务后，用同一 RTL 哈希复验，两套仿真器均通过 18 项。 [修复回执](results/fifo-roadmap/development-repair.json) · [封存件](results/fifo-roadmap/development-frozen.json) · [Icarus 评分](results/fifo-roadmap/independent-iverilog.json) · [VCS 评分](results/fifo-roadmap/independent-vcs.json)

## V2.7 同义务成本比较

固定一个合成 FIFO 设计的十个变体，一个正确控制和九种明确故障。两个计划在两套仿真器上均接受正确控制并发现九种预注册故障。两种计划的 18 项义务一致。每套仿真器的总采样周期从 670 降至 460，下降 31.3%。编译次数和仿真启动次数相同，比较过程无需调用模型。效果限于本开发谱系，墙钟波动单列。 [Icarus 成本回执](results/fifo-roadmap/cost-iverilog.json) · [VCS 成本回执](results/fifo-roadmap/cost-vcs.json)

## V2.8 跨项目独立评测

Foundation 和 MCDF 的本地冻结源码均通过独立 FIFO 记分板的 Icarus、VCS 台架资格。MCDF 使用显式端口映射和写入使能常量。两个样本是注册输出的接口资格样本，未进入当前 show-ahead 修复器，也没有提交模型候选参加盲评。

[台架资格回执](results/fifo-roadmap/project-qualification.json)

下一阶段的研究门槛是使用 30–50 个有公开规格、可复现原始失败及合格独立判据的案例。应按上游项目和 RTL 谱系留出，公开生成、候选封存和独立评分的输入与工件各自隔离。当前项目数和故障问题数均未达到该门槛。

## V2.9 实验冻结

公开合成语料、计量回执和封存候选保留在工程工作树。独立评分附带输入候选和台架哈希。V2.8 盲评和跨项目成本研究完成后再做研究发布。 [模型调用计量](results/fifo-roadmap/model-stages.json) · [工件摘要](results/fifo-roadmap/manifest.json)

## 复现入口

    ./aicflow guard -- python -m runtime.fifo_public check \
      --contract examples/fifo_public/contract.json --rtl examples/fifo_public/fifo.sv \
      --tool iverilog --output /path/to/new-public-run

    ./aicflow guard -- python -m runtime.fifo_public repair \
      --contract /path/to/public-contract.json --rtl /path/to/buggy.sv \
      --model-calls 2 --token-budget 24000 --output /path/to/new-repair-run

    ./aicflow guard -- python -m runtime.fifo_score \
      --frozen /path/to/new-repair-run/frozen.json --bench /isolated/bench.sv \
      --tool vcs --output /isolated/new-score-run

评分台架顶层为 aic_fifo_eval_tb，并在成功结束前打印 AIC_FIFO_EVAL_PASS。评分台架由评估侧持有。公开开发样例和独立评分之间以封存文件交接。本轮在封存完成后归档 [独立开发台架](results/fifo-roadmap/independent-development-bench.sv)。任何后续盲评均需另设隔离台架。

复算十变体成本用 tools.fifo_cost 的 --corpus 参数指向 examples/fifo_public/study-corpus.json，分别选择 iverilog 与 vcs。最终全仓 547 项测试通过。
