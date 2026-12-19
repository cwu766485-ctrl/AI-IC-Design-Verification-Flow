# Phase 3–4 验证引导修复方法

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

| Gate | 判定 | 本次 task04 A/B |
|---|---|---|
| 0 | 冻结 patch、apply、允许 RTL 范围和文件集合完整性 | PASS / PASS |
| 1 | VCS 编译，无编译错误 | PASS / PASS |
| 2 | 原失败 seed、完整成功标记和无非预期 fatal | PASS / PASS |
| 3 | 定向约束与相应检查器 | PASS / PASS |
| 4 | 私有三个随机 seed | PASS / PASS |
| 5 | 已资格化 gearbox block mandatory | PASS / PASS |
| 6 | Checker / Assertion 静态保护与执行中哈希校验 | PASS / PASS |
| 7 | 受信评价器审查公开 generic 规格语义 | PASS / PASS |

两组分别实际运行 3 个 compile 和 6 个 simulation 阶段。
原运行时 `independent_blind_debug.validate` 在每阶段检查原文件
哈希、退出码、完成标记和 fatal 诊断。新 `runtime.review`
将语义审查绑定 frozen candidate、配置、日志及 source hash。
这一判定适用于已有配置的挑战范围，XPM 和完整 DSM TX UVM
仍需额外 source-bound 资格验证。

多轮修复实验的后续入口为允许反馈的开发测试；先冻结每轮候选，
仅向模型反馈允许的开发结果；最终私有随机和 mandatory 一次执行，
禁止把隐藏日志返还模型。将预登记最大候选数 3 或 5 后比较。
本次两组首次候选即通过，不存在多轮验证反馈证据，
迭代控制器和多轮试验仍为 NOT_RUN。
