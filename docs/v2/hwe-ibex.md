# AICFlow HWE-Bench 开发实验

Rocky-8.10 WSL 2 上已使用 Docker Engine 29.10.2 的 rootless 模式。Docker 客户端选择 `aicflow-rootless`，Python SDK 使用同一 Unix socket。Docker Desktop 不参与这套 Linux 内的配置。服务有独立数据目录，WSL 重启后可以按下列方式恢复。

```bash
~/.local/aicflow-docker/start
source ~/.local/aicflow-docker/env
docker version
```

引擎、客户端及 HWE 环境分别位于 `~/.local/aicflow-docker` 和 `~/.local/share/aicflow-hwe`。专用 UID/GID 映射工具在 `/usr/local/libexec/aicflow-docker`，原发行版工具保持原权限。当前 rootless daemon 在该 WSL 会话没有 systemd cgroup 配额。资格运行将构建和评分并发限制在 1 和 2。

## 三题官方资格

固定 HWE-Bench harness 提交 `bbddb9b4cabb7107a4fd5b90f9cef808e5a69c36` 和数据集发布 `ef3f000`，使用其发布的 Ibex 每题容器镜像。Harbor 0.20.0 已生成三个任务目录。官方离线评分器对同一组题分别评分无补丁和作者参考补丁，评分容器禁用网络。

| Ibex PR | 故障版 | 作者参考版 |
| --- | --- | --- |
| #54 | FAIL | PASS |
| #907 | FAIL | PASS |
| #1383 | FAIL | PASS |

两组各完成三题，均没有评分器错误。回执固定数据摘要、三个镜像摘要和两组评分结论。三个题目用于开发资格，保留其余项目为后续盲评候选。[资格回执](results/hwe-ibex-qualification.json)

## 双模型试运行

对每题以 Astra `ultra` 规划、Sol `medium` 生成候选。输入包含公开题面和该题的一个故障 RTL 文件。模型阶段没有读取隐藏测试或参考补丁。第一个符合编辑约束的候选在评分前封存，评分结果不反馈到候选选择。

| Ibex PR | 官方评分 | 回执 |
| --- | --- | --- |
| #54 | resolved | [候选](results/hwe-ibex-pr54-selection.json) · [评分](results/hwe-ibex-pr54-score.json) |
| #907 | unresolved | [候选](results/hwe-ibex-pr907-selection.json) · [评分](results/hwe-ibex-pr907-score.json) |
| #1383 | resolved | [候选](results/hwe-ibex-pr1383-selection.json) · [评分](results/hwe-ibex-pr1383-score.json) |

三题评分均完成，没有基础设施错误。#907 的封存补丁没有修复官方探测。结果为同一项目三道开发题的 LLM 通道试运行。后续的 #907 规则和混合对照已完成，见下节。跨项目盲评尚未运行。

## #907 公开探测与 A/B/C 对照

从公开题面构造两条观测。两字缓冲、译码端暂停时，未补齐的跨字指令应促使总线发出下一字请求 `0x108`。返回该字后，译码端应在 `0x106` 接收拼接好的指令 `0x12340093`。原始 RTL 和先前冻结的 LLM 补丁都在第一条失败，参考补丁通过两条。这是单独编写的公开台架，未取用 HWE 隐藏激励。

冻结版 V1.9 接收同一探测的两项观察。它的展开视图和 Icarus 仿真使用综合宏，规避老仿真器对供应商 SVA 的语法限制。公开探测仍由自己的检查器断言。规则生成时头文件使用 V1.9 接受的 `.svh` 后缀，待交付 RTL 的两份文件及其接口沿用原文件名。V1.9 的额外完整搜索尝试 24 个候选，均未获得通过探测的补丁。

| 组别 | 候选槽位使用 | 公开探测通过 | 官方评分 |
| --- | ---: | ---: | --- |
| A 固定规则 | 3 | 0 | 无封存补丁 |
| B 双模型 | 1 | 1 | unresolved |
| C 混合 | 3 | 1 | unresolved |

A 三项分别停在编辑预算、编译和行为检查。B 和 C 选中同一份两文件补丁。它恢复了公开场景的请求和指令拼接，官方隐藏评分仍失败。结果表明该公开探测能排除旧补丁，覆盖尚不足以判定该缺陷已解决。它也没有证明混合候选通道带来额外通过。与旧 #907 运行相比，本轮同时扩展了可编辑文件和公开证据，下结论时保留两项变化。

[公开探测与三组封存](results/hwe-ibex-pr907-probe-abc.json) · [固定 V1.9](results/hwe-ibex-pr907-probe-v19-summary.json) · [B 官方评分](results/hwe-ibex-pr907-probe-B-score.json) · [C 官方评分](results/hwe-ibex-pr907-probe-C-score.json)

如需复算三组选择，使用 `tools.ibex_prefetch_experiment`，并传入 `--previous-selection docs/v2/results/hwe-ibex-pr907-selection.json` 与 `--llm-receipt docs/v2/results/hwe-ibex-pr907-probe-llm-proposals.json`。两份封存补丁由原评分入口分别运行。

## CVA6 跨项目开发用例

CVA6 #3059 的官方容器资格通过。无补丁的原版在压缩指令解码测试中失败，作者参考补丁通过。随后仅把公开题面和故障版 `core/compressed_decoder.sv` 交给 Astra `ultra` / Sol `medium`。冻结的补丁在断网容器评分中 resolved。同一评分入口与 Ibex 共享，CVA6 的实例镜像和数据摘要各自固定。CVA6 #3107 的实例镜像下载超时，未计入结果。一个 CVA6 成功验证了工作流可迁移到第二个仓库，项目级泛化收益仍待多题盲评。[资格回执](results/hwe-cva6-pr3059-qualification.json) · [双模型候选](results/hwe-cva6-pr3059-selection.json) · [官方评分](results/hwe-cva6-pr3059-score.json)

## 磁盘停止与评分

`tools.hwe_offline_score` 调用固定的上游评分器，为它创建的容器标注 `aicflow.experiment`。使用同名的守卫标签，任务结束或 F 盘低于 20 GB 时清理该任务的容器。不会清理其他引擎、任务或镜像。

```bash
source ~/.local/aicflow-docker/env
HWE="$HOME/.local/share/aicflow-hwe"
RUN=$(mktemp -d "$HWE/qualification/replay.XXXXXX")
export AICFLOW_HWE_LABEL="ibex-replay-$(date +%s)"
./aicflow guard --docker-label "$AICFLOW_HWE_LABEL" -- \
  "$HWE/venv/bin/python" -m tools.hwe_offline_score \
  --dataset_files "$HWE/qualification/cases.jsonl" \
  --patch_files "$HWE/qualification/reference.jsonl" \
  --workdir "$RUN/work" --output_dir "$RUN/report" --log_dir "$RUN/logs" \
  --max_workers 2 --max_workers_build_image 1 --max_workers_run_instance 2
```

用相同的公开数据重跑候选生成时，执行 `./aicflow guard --docker-label "$AICFLOW_HWE_LABEL" -- python -m tools.hwe_ibex_pilot --dataset "$HWE/qualification/cases.jsonl" --case 54 --out "$RUN/selection" --label "$AICFLOW_HWE_LABEL"`，再用新工作目录把评分输入指向该目录的 `patches.jsonl`，并用 `--specifics lowRISC/ibex:pr-54` 只评分该题。模型候选和官方评分回执分别保存。

使用实际容器模拟一次低盘空间停止，守卫清理了目标标签的容器，另一个实验标签的容器继续运行。加入两文件编辑检查后，全量 461 项 Python 测试通过。实际 F 盘剩余 56.9 GB。
