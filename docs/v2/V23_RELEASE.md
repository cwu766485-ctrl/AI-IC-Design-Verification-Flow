# V2.3 工程收口 · 2027-01-01

V2.3 冻结混合候选、预算计量、失败反馈和独立验证入口。R2 使用 Astra Ultra 编制紧凑计划，Sol medium 保留公开 RTL 阅读和仿真能力，并按实际用量核算共享预算。Ibex #907 的整组复测中，A、B、C、D 均在原 350,000 token 上限内通过同一独立 HWE 评测。

本次工程验收以已见开发集和可追溯的实验回执为范围。R1 的 D 超限、F2 首跑超限以及 R2 首轮 A 和 B 超限均保留。两轮 R2 的 D 用量分别为 284,999 和 295,613 token。现有病例不足以证明编排、结构化反馈或 V1.9 带来普遍修复收益。未见设计的预注册盲评仍属研究后续工作。

- [统一协议与运行命令](V23_EXPERIMENT_PROTOCOL.md)
- [R1 原生 Codex 对照](V23_BASELINE_REPORT.md)
- [V1.9 消融](V23_RULE_ABLATION.md)
- [失败反馈消融](V23_FEEDBACK_ABLATION.md)
- [Ultra 诊断](results/v23/r2/ultra-diagnosis.json)
- [R2 首轮](results/v23/r2/first/comparison.csv)
- [R2 复测](results/v23/r2/repeat/comparison.csv)

独立执行 V2.3 的 R2 对照时，用 tools.v23_feedback 的 compact-v1 配置分别完成 A、B、D，再用 tools.v23_compact_compare 生成 C。具体参数沿用统一协议，E 由 V2.4 分支提供。
