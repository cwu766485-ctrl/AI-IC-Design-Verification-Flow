# Phase 2 自主根因诊断

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

## 标准化输出合同

保留 M4 的结构化精确评分字段：

- schema_version 与 challenge_id
- root_cause_class、primary_module、primary_signal
- causal_facts、patch_invariants、revalidation_stages

V1.0 在同一个 diagnosis.json 中增加 diagnosis_details，提供
可追溯因果分析。一份合规 JSON 包含：

```json
{
  "first_failure_cycle": "UNKNOWN",
  "failure_time": "UNKNOWN",
  "root_cause": "<因果解释>",
  "causal_propagation": ["<传播步骤>"],
  "related_signals": ["<相关信号>"],
  "supporting_evidence": [
    {"path": "failure.log", "start_line": 1, "end_line": 1, "excerpt": "<实际原文>"}
  ],
  "proposed_fix": "<修复方案>",
  "confidence": 0.5
}
```

上面只展示字段结构。实际 evidence 必须指向公开 packet 内
可读取文件，行号范围从 1 开始，引用必须在所声明行中真实存在。
拒绝路径逃逸、缺失字段、错误时间单位、非有限 confidence 数值、
负数周期或虚构原文。first_failure_cycle 可为 UNKNOWN。
仿真时间戳独立记录为数值及合法时间单位；无足够时钟及 reset
基准时不进行未经证实的周期转换。

## 冻结与评价

独立模型自行写入诊断和可选 candidate.diff；launcher 验证
结构及证据后使用原 M4 freeze 将完整 JSON、可选补丁和受信
attestation 固定，再访问评分 key。仅诊断试验允许无补丁；
既有 M4 候选验证在没有补丁时返回 NOT_RUN。
V1.0 保留旧结构化评分字段和集合匹配规则，
diagnosis_details 扩展不会改变历史评分键的语义。
模块定位、信号定位、根因类别及因果事实分别记录匹配结果。
自由文本语义等价可能需要同一盲化评审准则进行额外核查；
严格匹配分数不能直接替代语义正确率。
既有 key 未固定 first_failure_cycle 的任务，其周期准确度为 UNKNOWN。

本轮优先执行一个历史 DSM TX 故障的 A/B 冒烟实验；
六个不同任务的独立诊断完整验收仍需逐项完成。
