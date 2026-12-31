# Round 1 · HWE-bench 历史缺陷离线复现

**严格确认 46 个不同的历史 PR，达到本轮至少 30 例的离线复现目标。** 这 46 例共含 47 项具名检查，全部有故障版本失败、官方参考修复后通过的本地记录。三个仓库分别提供 22、17、7 例。故障之间可能共享代码，不能据此主张拥有 46 个独立工程样本。

数据取自 [HWE-bench v1.1 固定快照](https://huggingface.co/datasets/henryen/hwe-bench/tree/ef3f000af6abdb4a8b4ba6292069694f4d17f14d)。完整 JSONL 摘要为 `89864f576c38eace67bf2f4b4279558621e12559b9fefc908ba8fc4be0164bf1`。载入时核对摘要、仓库分布和 PR 唯一性。逐题回执、未尝试原因和阻塞类别见 [bench-results.json](bench-results.json)。

| 原始项目 | 目录总数 | 严格复现 | 尝试后阻塞 | 未适配 |
|---|---:|---:|---:|---:|
| lowRISC/ibex | 35 | 22 | 13 | 0 |
| openhwgroup/cva6 | 35 | 17 | 18 | 0 |
| chipsalliance/caliptra-rtl | 16 | 7 | 9 | 0 |
| lowRISC/opentitan | 245 | 0 | 0 | 245 |
| OpenXiangShan/XiangShan | 54 | 0 | 0 | 54 |
| chipsalliance/rocket-chip | 32 | 0 | 0 | 32 |
| **合计** | **417** | **46** | **40** | **331** |

## 这个数字衡量什么

目标是检查基准是否能在本机稳定构建并产生可对照的行为。评测端使用官方未改的 `tb_script`、`test_patch` 与 `fix_patch`，分两次独立启动沙箱。只在第二次提供参考修复。两臂都从同一 Git 存档解开源文件，先应用测试补丁，第二臂另应用修复并做反向可应用性检查。默认用 PR base SHA。官方准备脚本明确检出其他 40 位提交时按该 SHA 取基线。只解析检出行，不执行上游安装脚本。对稍后补取成功的三个 Caliptra 快照，另存 `initial_status=BLOCKED_SOURCE`。当时无任何仿真日志，取齐源码后才各自首次执行。没有按输赢替换任务。

本机缺少 Docker 和 Podman。运行使用本地 Verilator 工具链和 `bubblewrap`，不等于[官方 Harbor/Docker 评分流程](https://github.com/pku-liang/hwe-bench)。OpenTitan 官方镜像依赖 VCS，未启动商业工具或调用许可证。其余 86 个 Chisel 任务不在当前 Verilog 适配范围。未递归拉取子模块，也未模拟完整容器工具安装。因此不能把构建阻塞理解成上游失败。这批数据没有运行 Agent、没有生成新修复，也不能用于计算 Agent 成功率。

全部 417 例都放在 `external_eval`，按上游所有者记录血缘，和合成训练、验证、测试分离。评测端独占原始数据和参考答案。候选侧接口只允许仓库名、基线版本和公开问题说明。这里没有向模型发送这些信息。仿真子进程使用新用户、进程和网络命名空间，显式构造环境，临时写入内存文件系统。它只读挂载本例输入、系统工具、隔离工具包和预检编译缓存，不能看到本机登录目录、完整数据集、其他任务、源码仓库历史或模型权重。输出、执行轨迹及测试源码均不公开。

## 判定与失败

主口径要求两侧都有测试启动、编译器调用、仿真二进制成功执行的记录。保留首版受限进程名和无空格测试名解析器，精确核对全部规定的 FAIL→PASS 测试名、状态、脚本退出码及结果块数量。额外审计逐一比对原始输出和进程日志摘要，确认成功链接后执行了对应文件名。超时、缺工具、编译失败或单纯在文本里写着测试失败均不能证明行为缺陷。统计以 PR 为单位。

| 阻塞记录的首个识别类别 | 例数 |
|---|---:|
| 工具或设计不兼容 | 9 |
| 缺少依赖或硬编码的工具路径 | 7 |
| 缺少 RISC-V 工具 | 6 |
| 非标准测试名或仿真产物名 | 5 |
| 缺少 FuseSoC | 4 |
| 缺少完整仿真证据 | 4 |
| 补丁或源文件不匹配 | 4 |
| 独立工具环境未带入 Icarus | 1 |

五个非标准名称的任务在分析日志时发现。仅对原始回执增加能识别多词名称和自定义链接目标的诊断检查，均满足扩展口径。结果单列为 `extra_parser_f2p`，不回写原始判定，不计入 46。其余分类为基于文本特征的首轮分流，可依据受限日志继续排查。一次成功的配对运行只能确认在这套测试上复现，不证明重复运行稳定性或修复完整性。

## 公开复核与本地复现

从研究仓库根目录运行。第一条只核对公开结果中的计数、分区和证据字段，无需联网。它不验证真实机器上的原始轨迹。第二条只运行本模块的合成单元测试。

```bash
python -B docs/v1.6/bench_verify.py
python -B -m pytest -q tests/test_v16_bench.py
```

参考环境为 Rocky Linux 8.10 x86_64、Python 3.12、Git 2.43.7、bubblewrap 0.4.0、strace 5.18、Verilator 5.054、GCC 14.2.1、ccache 4.11.3。需要启用非特权用户与网络命名空间，安装 Perl、基础编译器开发文件、GNU make、rpm、rpm2cpio、cpio、tar、unzip 和 curl。准备步骤需要联网下载固定摘要的官方数据和编译工具，另从三个公开仓库按具体提交读取源码。RPM 仅验签并解开到新缓存，不安装到系统。应在可信主机、全新私有目录执行。参考批次的只读编译缓存只含两个预检小例的工具产物，使用空缓存也可以运行。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
B="$RUN/cache"
bash tools/v16/bench_prepare.sh "$B"
python -B -m tools.v16.bench --root "$B" --out "$RUN/catalog"
python -B -m tools.v16.bench --root "$B" --out "$RUN/offline" --jobs 5 --run
python -B -m tools.v16.bench_audit --dataset "$B/hwe.jsonl" "$RUN/offline" > "$RUN/replayed.json"
```

每臂超时 180 秒，输出与进程日志中的时间、PID 和地址会变化，重跑时比较基线、判定和具名检查计数。保留首批原始目录时，下面的命令可以逐字节复算本次公开汇总。三段输入分别为 Ibex 与 CVA6、Caliptra、原先缺源码的三个 Caliptra 任务。若同一题已有测试记录，重合的批次会被拒绝。

```bash
python -B -m tools.v16.bench_audit --dataset "$B/hwe.jsonl" "$B/run" "$B/cal" "$B/fetched" | diff -u docs/v1.6/bench-results.json -
```
