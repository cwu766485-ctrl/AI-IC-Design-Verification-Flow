# Phase 19 基线锁定与复现

2026-12-20。本地 `aicflow-v1.2-robust-cost-aware-rtl-debug` 独立工作树，基于 `v1.1.0-rc1` 指向的 `4538f22c2eaea4d6b036df02f073431697641cd4`。已核验工程提交 `f4d5d89710d2dd20084224ffc341e0626fdb319c` 为祖先，两提交之间 runtime/tools/tests 无差异。origin 身份为 `cwu766485-ctrl/AI-IC-Design-Verification-Flow`。

**G19 PASS**。Python 3.12.13，复用已安装的 pyslang 12.2.0、pyvcd 0.5.2；通过 PYTHONPATH 引用可信依赖目录，仓库模块来自 RC 工作树。原 451 项测试全部通过、无跳过。原措辞探针正例 5/5、同义 0/5、反向 5/5。六题完整排名（包含各原消融）、原始输入哈希、所有原比较的三次响应及状态哈希均逐项相等；独立 CLI 回放 18/18，核验 124 项采样引用（64 个独立采样键，按题计）。生成清单的版本、运行耗时和输出路径会随本次运行记录变化。

| 开发任务 | 候选数 | 首相关排名 | 全池召回 |
|---|---:|---:|---:|
| 01 | 1639 | 1 | 40% |
| 02 | 830 | 681 | 100% |
| 03 | 1561 | 1 | 85.71% |
| 04 | 133 | 1 | 50% |
| 05 | 33 | 1 | 100% |
| 06 | 2967 | 1 | 100% |

Top-1、Top-5 均 5/6，MRR 0.833578，全池宏召回 79.2857%，初包宏召回 32.26%，两包 38.81%，Task02 日志压缩 99.43%，精确引用错误 0。原五项正式离线门槛与五项工程目标均复现。独立评价六题，真实模型会话 0、盲测 0。

## 私有复现目录

`/var/tmp/aicflow-v12.yrynSrbw` 保存 wording-v11.json、base16r、base16r-eval、cache16r、generate.log、replay.log、eval.log。原测试 XML 为 `/var/tmp/aicflow-v12-4538f22/baseline-tests.xml`。私有目录中的具体引用及数据不进入 Git。

```bash
export PYTHONPATH=/var/tmp/aicflow-v10-phase8/v11-probe-env/lib/python3.12/site-packages
umask 077
RUN=$(mktemp -d /var/tmp/aicflow-v12.XXXXXXXX)
READY=/var/tmp/aicflow-v11-phase8/ready
python -m pytest -q tests --junitxml="$RUN/baseline-tests.xml"
python -m tools.phase16r_wording_probe > "$RUN/wording-v11.json"
python -m runtime.phase16r generate --catalog "$READY/catalog.json" \
  --baseline /var/tmp/aicflow-v11-phase16q-final --output "$RUN/base16r" --cache "$RUN/cache16r" --jobs 2
python -m tools.phase16r_replay --catalog "$READY/catalog.json" --frozen "$RUN/base16r" --cache "$RUN/cache16r"
python -m runtime.phase16r evaluate --output "$RUN/base16r" --evaluation "$RUN/base16r-eval" \
  --annotations "$READY/development-annotations.json" --designs /var/tmp/aicflow-v11-phase16g-designs.json
```

以上命令在 RC 原工作树运行。原封签的 16Q 生成清单、16R 生成清单、16R 评价摘要及公共目录、开发评价输入、设计分组的完整 SHA-256 均与 V1.1 Phase16R 报告吻合。正式方法与门槛详见 [预登记](preregistration.md)。

原历史用量 `/var/tmp/aicflow-v10-campaign/normalized-results-final.json`、Phase9 结果 `/var/tmp/aicflow-v11-phase9-e2/results.json`、Phase17 第六轮计划 `/var/tmp/aicflow-v11-phase17-round6-plan.json` 的完整 SHA-256 同样与报告匹配。已结束 Task03 两轮配对的本地目录位于 `/var/tmp/aicflow-v11-phase17-cd-01/task03-r1` 和 `/var/tmp/aicflow-v11-phase17-efficiency-01/task03-r1`，仅记录位置供后续独立阶段审计，本阶段生成器未使用其中的会话、补丁或真实修复信息。
