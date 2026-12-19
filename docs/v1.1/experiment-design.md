# V1.1 Phase 9 对照实验设计

项目目标为 hardware-aware RTL debugging 与 budget-constrained evidence
selection。共同框架使用 V1.0 已验证的独立 Codex CLI、冻结公开输入、可信 VCS
网关、候选 RTL 修改完整性检查、独立隐藏回归及语义评审。

## 预登记方案

| 组别 | 工程能力 |
|---|---|
| A | 普通 Codex shell 与公开工程输入 |
| B | V1.0.0 原 Runtime Bundle 和工作流，使用修正后的复现客户端 |
| C | 通用确定性日志压缩、精确原文 Evidence ID、增量基础证据预算 |
| D | C 的能力，加上 RTL AST、依赖图、波形、时序反向切片及硬件感知排序 |

所有组均可按需读取公开工程与完整原日志，可通过同一受控网关申请原始复现或
对候选补丁执行公开原 seed 仿真。保留独立评估规则与隐藏测试。B 的技能目录
文件从基线 commit `cb47841` 提取，相同的公开验证接口作为实验共用工具。
C 的 BasicDebug 不构建 AST、依赖图或波形索引。

预登记底层模型 `gpt-6.2-sol`，reasoning effort medium，与 V1.0 实验相同。
每会话使用 500,000 Input+Output Token 资格线、50 次工具调用、2 次公开仿真、
600 秒限制。缓存输入属于输入 Token。模型 CLI 在 turn 完成后报告实际
usage，Token 限制属于软资格线。实际超额消费计入总成本。分析时间包含于
Phase 9 端到端时间，额外记录可信分析的 CPU、峰值 RSS、AST/graph、
waveform 与 slicing/ranking 时间，独立评估 EDA 开销分开记录。

| 顺序 | 内容 | 最大新增会话 |
|---|---|---:|
| E0 | 离线重分析 78 个历史会话 | 0 |
| E1 | 六任务离线确定性分析 | 0 |
| E2 | Task02 A/D | 2 |
| E3 | Task03、Task06 A/D | 4 |
| E4 | Task02、Task03、Task06 B/C | 6 |

累计软预算为 6,000,000 实际报告 Token，最多 12 次新会话
（包括技术失败）。采用顺序执行。每个任务预留历史实际最坏消耗，而非名义
500K 资格线；Task02 为 2,884,535、Task03 为 744,183、Task06 为
770,684 Token/会话。启动配对前要求剩余预算足以覆盖该任务的两次预留，
第一会话完成后复查。未知 usage 时停止新增会话。

E2 扩大门禁在运行前确定：两组隔离通过、实际使用量可取得、公开故障复现，
D 有经过程序转换的精确引用及实际候选补丁提交，D 输入消耗恶化不超过
10%，并且输入消耗或工具调用数至少一项有所改善。该门禁用于判断工程稳定性
及实验资源；是否满足 60% 输入降低等研究目标另行计算。任何失败、超预算、
技术失败或未运行计划项均保留。

E5 held-out 任务保持独立封签。本轮范围仅为开发集三任务的有限对照。
核心预算和验证接口在 E2 启动前冻结。另在 B 启动前绑定 V1.0 运行文件原始
字节，保留共同修正的复现/验证客户端以及预登记预算。

## 复现入口

可信侧任务目录及答案路径见 [Phase 3–8 报告](phase3-8-report.md)。原始
结果位于私有实验目录，不公开模型会话原文、源码或修复补丁。

```bash
python -m runtime.phase9_offline e0 --normalized <historical-normalized.json> \
  --roots-parent <historical-private-parent> --output <e0-report.json>
python -m runtime.v11_development --catalog <ready-catalog.json> \
  --annotations <development-annotations.json> --output <frozen-dev-ranks> --jobs 3
python -m runtime.phase9_offline e1 --catalog <ready-catalog.json> \
  --annotations <development-annotations.json> --ranks <frozen-dev-ranks> \
  --output <e1-output-dir>

python -m runtime.phase9 --root <new-private-campaign> \
  --catalog <ready-catalog.json> --history <historical-normalized.json> \
  --key-dir <private-key-dir> --model gpt-6.2-sol --effort medium

python -m runtime.phase9_results --root <private-campaign> \
  --key-dir <private-key-dir> --evaluate --jobs 2
python -m runtime.phase9_results --root <private-campaign> \
  --prepare-reviews --rubric <frozen-semantic-rubric.json>
# 可信评审者根据中性记录与冻结标准生成审查 receipt 后再统计
python -m runtime.phase9_results --root <private-campaign> \
  --rubric <frozen-semantic-rubric.json> --output <new-private-result.json>
```

必须在所有候选响应冻结且新的模型会话结束后进行私有答案匹配、回归和语义
评审。对预算外有效候选进行探索性回归时，保持其预算资格为失败。

## 统计口径

对全部已启动会话统计实际 provider 使用量，包括缓存输入、非缓存输入、
输出、工具调用、仿真、墙钟时间以及 EDA 和分析开销。预算内验证修复作为
Tokens per Verified Repair 等成本指标的分母，未产生预算内验证修复时
该成本记为 UNKNOWN。对预算外候选的有效回归结论单列，不计入预算内成功。

可观察模型工具输出与明确源码读取范围由现有 Profiler 记录。对日志与 RTL
可观察规模，额外提取完成工具输出中的可精确识别文本与显式证据内容；
变换、截断及 provider 内部实际可见完整上下文仍存在不可观察部分，
因此模型真实可见字节/行数保留 UNKNOWN，报告可观测下界及代理指标。
实际货币成本亦保留 UNKNOWN。

A/D 是总系统差异，B/C 是通用上下文优化差异，D/C 才能进一步区分硬件专用
分析的贡献。实际样本规模不足时，不声称统计显著性或普遍优越性。
