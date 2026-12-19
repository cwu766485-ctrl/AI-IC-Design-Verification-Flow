# 产品级 mandatory regression

使用可信历史源码归档于新的私有快照中，按实际独立候选源码绑定执行相关项目的已有测试。全程保留原工作树，评估环境与 Agent 隔离。VCS 使用本机已有许可。原始日志、源码和测试数据保留在可信端。

## NMAForge

从产品历史提交 `23715fde` 归档，对三个任务分别覆盖其封签 CCL 源码及高预算 A 组冻结候选。各执行原有顶层 smoke 与 `make ai_run AI_RANDOM_CASES=20 AI_SEED=12345`，保留真实 UVM 检查和终止标记。每项产品快照拥有独立的候选源清单、补丁摘要、日志摘要。

| 任务 | 顶层 smoke | 顶层随机 20 cases | 两阶段 EDA 时间（秒） |
|---|---|---|---:|
| task01 | PASS | PASS | 16.372 |
| task02 | PASS | PASS | 17.177 |
| task03 | PASS | PASS | 16.258 |

CCL 每个候选另行执行原失败 seed、定向、隐藏随机和 mandatory 在内的 124 个配置阶段。顶层验证绑定上述代表性候选源码，其他等价候选需按照源码实际验证范围解读。

## DSM TX

基于 `19d29536` 产品归档，task04 独立候选和 task05 恢复后的干净 RTL 分别在 generic FIFO 与 AMD Vivado 2026.1 真实 XPM 仿真模型上运行。

初次使用单帧以及扩展三帧向量进行产品覆盖时，候选与参考均出现历史 `CDC_FRAME_END` 覆盖监控失败。检查现有 DSM 历史找到可信 DV 后续提交 `af22d2a7f86ccc77ac7a3b9f04e671316a607d0f`。在新的独立评价快照上仅应用该历史覆盖监控修订，支持独立端口接受的 TLAST 边界；保留比较、断言与故障报告。此修订是既有产品 DV 的资格修复，与 Agent 的 RTL 补丁分开。原始失败日志保留。

| 既有测试 | task04 候选 | task05 恢复参考 |
|---|---|---|
| generic 七项 UVM 套件 | PASS | PASS |
| generic reset release | PASS | PASS |
| generic AXI-Lite | PASS | PASS |
| 真 XPM 七项 UVM 套件 | PASS | PASS |
| 真 XPM reset release | PASS | PASS |
| 真 XPM AXI-Lite | PASS | PASS |

两份产品快照均完成预期正向和负向验证、原有 AXI-Lite coverage merge。VCS 版本 V-2023.12-SP1。task05 独立修复后的 FIFO RTL 内容与已验证干净参考文件完全相同，task04 独立候选与先前 Pilot 的补丁内容一致。

## NutShell Cache

基于产品历史 `91ff093` 完整归档，参考使用受信任历史修订，候选使用已冻结的真实独立补丁。候选补丁 SHA 与合格高预算会话中产生的补丁一致，使用相同源码结果进行证据绑定。实际采用已安装的 Ubuntu WSL Native OSS CAD Suite Verilator 5.053、Picker 0.9.0-HEAD-c100874、Toffee 环境。为启动合法本地工具恢复 WSLInterop 的运行期 binfmt 注册。两份私有产品快照使用更小 C++ 输出分组的 Verilator 编译参数降低内存峰值，原 RTL、断言、验证用例保留。第一次内存压力过高的编译中止记录保留。

已完成参考与候选原生构建（各 538 秒）以及 `coherence_regression`（253/254 秒），原有六次仿真、目录 MSHR 验证与合并 coverage 通过。其余原产品目标已分阶段完成，详见下方最终门禁收据。

### NMAForge 扩展产品门禁

依据历史 `PRODUCT_BASELINE.md` 再运行三份候选的原有 CNM、预检查、非 CNM、DMA 异常、顶层 UVM aggregate、X-prop 和真实 Compute Cluster 顶层 UVM。原始产品归档的每份候选在软件读取的 RTL 内容上仅有各自允许的一个 RTL 文件变化。首次两份 UVM aggregate 并行时默认秒级输出目录发生冲突，出现 VCS 数据库损坏；保留该日志，并以显式独立 `P2_DUT_COV_OUT`、`COMPUTE_CLUSTER_UVM_OUT` 重跑三份候选。所有修复候选遵循同一原有断言、scoreboard 和覆盖门禁。

| 既有产品门禁 | task01 | task02 | task03 | 干净参考 |
|---|---|---|---|---|
| `ai_cnm_signoff` | PASS | PASS | PASS | NOT_RUN |
| `ai_precheck` | PASS | PASS | PASS | NOT_RUN |
| `ai_no_cnm_check` | PASS | PASS | PASS | NOT_RUN |
| `ai_dma_error_stress` | PASS | PASS | PASS | NOT_RUN |
| `uvm_p2_dut_cov_regress` | PASS | PASS | PASS | PASS |
| `uvm_xprop` | PASS | PASS | PASS | NOT_RUN |
| `uvm_compute_cluster_regress` | FAIL | FAIL | FAIL | FAIL |

最后一项在 seed 20261025 获得相同的 80.0% applicable compute coverage，UVM ERROR/FATAL 均为 0，原有 100% 覆盖 gate 返回非零。NMAForge 历史 `PRODUCT_BASELINE.md` 已记录该 gate 在 V1.7/V1.7.1 的相同既有问题（`matrix_banked_fault_cancel` 与 `cplq_full` 未命中）。此次使用同一干净 `23715fde` 参考复现，归类为产品基线覆盖缺口，产品级全面验收保持 FAIL；需要在原产品验证中补充真实合法覆盖激励。未修改门禁或降低覆盖阈值。

### NutShell 完整产品门禁收据

候选与可信参考均执行原 `coherence_full_system_verify` 组合入口。各运行达到 1500 秒的总超时（exit 124），已经依次完成模块、总线、AXI lint/e2e/backpressure、既有 formal、原生 coherence regression、Python/AXI/stress 和 mutation 阶段。剩余原始目标按独立命令执行，保留整套组合超时记录。

MUM 与全系统 coverage 首次单独执行时产品证据回调依赖历史 Git 源码身份，归档快照缺少 Git 元数据。可信侧先附加真实 `91ff093` 浅层 Git 对象，MUM 11/11 通过；全系统 81 项测试通过，但旧证据门禁另有硬编码 `workspace/nutshell_cache` 的历史 monorepo 路径。随后在完全独立的可信评价目录恢复该原始目录层次，并提交实际已测试源码至本地临时仓库，保持原证据门禁逻辑、RTL、检查器及测试不变。为了降低内存占用与重复编译，实际已编译的 Verilator 主程序和 Picker wrapper 由可信 Makefile 构建入口核对源文件与二进制哈希后复用，测试命令照常执行。原始失败与恢复路径均保留。

| 原有目标 | 真实候选 | 可信参考 |
|---|---|---|
| 原生编译 | PASS | PASS |
| coherence modules/bus blocks/AXI lint/e2e/backpressure | PASS | PASS |
| 既有 coherence formal | PASS | PASS |
| coherence regression | PASS | PASS |
| coherence Python verify / AXI Python | PASS | PASS |
| stress / dense set stress | PASS | PASS |
| RTL mutation | PASS | PASS |
| benchmark v4 | PASS（24 rows） | PASS（24 rows） |
| MUM contract | PASS（11/11；5s） | PASS（11/11；5s） |
| Full system coverage + evidence gate | PASS（81 passed, 1 skipped；43s） | PASS（81 passed, 1 skipped；44s） |
| Required bins / crosses | 53/53、37/37 | 53/53、37/37 |
| 原完整组合单次运行 | BLOCKED（1500s timeout） | BLOCKED（1500s timeout） |

上述组合入口的各实际门禁均有完成证据；组合单次超时单独保留。候选 RTL SHA-256 `6e655b4e78a99245b1ae99e30f0d940a868dc8429e4dd7a7a633ecfabf43817c` 与六项合格独立运行的同一冻结候选文件及补丁一致。可信侧临时证据提交分别为 `1196919d1097d42b625596147213578414fb53c1`（候选）与 `52d1a99b62cf9642a1c8cc7ce75ea1d74e937bdc`（参考），是本地评价绑定提交。私有证据归档文件清单 SHA-256 `8b0759140abeeedfd4e877b3024018a254cf005978e18ed0fc9ecbff9e204279`。

## a2dd285 历史产品门禁判断

| 产品 | 实际产品验收 | 说明 |
|---|---|---|
| NMAForge | FAIL | 已复现干净参考与三个冻结候选均为 80% 的历史覆盖 gate 缺口；其他已运行顶层门禁通过 |
| DSM TX | PASS | generic 与真实 XPM 的既有 UVM、reset release 和 AXI-Lite 全部通过 |
| NutShell Cache | PASS（分阶段） | 所有原配置目标通过，全系统独立证据 gate 53/53、37/37；整套单次运行超时记录保留 |

## Phase 8 最终产品验收更新

历史覆盖 FAIL 如上原样保留。本轮在四份新私有 `23715fde` 产品快照上应用完全相同的合法 DV 补丁，恢复 monitor 的观测链并加入实际 Matrix/CNM parity-owner、completion queue 满状态与释放的真实事务。Reference 和三个冻结候选在三 seed 共 12/12 达到原 100% focused compute 门禁，UVM ERROR/FATAL/WARNING 为零，URG assertion failure/incomplete 为零，36/36 原有产品目标通过。三份代表性挑战候选另行重新执行 372/372 配置阶段，所有通过收据保留。

| 产品 | V1.0 发布验收 |
|---|---|
| NMAForge | PASS（四份快照，12/12 focused seed，36/36 产品入口） |
| DSM TX | PASS（generic + 真 XPM，保留原 DV 资格历史） |
| NutShell Cache | PASS（分阶段，组合超时保留） |

产品验证范围绑定代表性候选及精确同源 RTL，具体 32/55 合格修复的产品绑定见 [完整性审计](experimental-integrity-audit.md)。详见 [NMAForge 覆盖关闭](nmaforge-coverage-closure.md)。
