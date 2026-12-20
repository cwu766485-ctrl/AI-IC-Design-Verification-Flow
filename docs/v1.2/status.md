# V1.2 执行进度 · Phase 21

2026-12-20，分支 `aicflow-v1.2-robust-cost-aware-rtl-debug`。

| 阶段 | 工程执行 | 研究门槛 |
|---|---|---|
| Phase 19 | 完整基线复现、冻结与预登记 | G19 PASS |
| Phase 20 | 原池审计、P1 扩展、同数量对照、四类消融构建、冷/热一致性完成 | G20 工程约束通过；正式六题召回 DEFERRED_PHASE23 |
| Phase 21 | 无波形静态检索、证据交付、三种方式比较、补采设计冻结 | G21 FAIL（语义组及前两次交付） |
| Phase 22–26 | 未执行 | NOT_RUN |

新旧全量回归 **495/495 PASS，0 skip**，含 Phase20/21 的 44 个合成测试。V1.1 基线的 451 项回归及六题原排序、历史回复、原指标逐项复现。P0/P1 候选总数 7163/7235，唯一源码行按题合计 8021/8188，身份保留 100%。G21 的 Task02 首相关排名仍为 681；零精确引用错误，有波形任务的排序回退保持逐项一致。

本轮按任务书保留正式负结果，补充诊断在独立冻结目录保存。正式算法没有根据结果重新选择。真实模型授权与新增会话均 0，未重跑真实 DUT，独立盲测未访问，原 V1.1 分支保持冻结。

- [基线复现](baseline.md)
- [预登记](preregistration.md)
- [Phase 20 覆盖审计与扩展](phase20-recall.md)
- [Phase 21 静态与交付结果](phase21-static.md)
- [独立观测补采设计](observation-request.md)

私有完整产物 `/var/tmp/aicflow-v12.yrynSrbw`。最终回归 XML 为 `v12-complete-tests.xml`。工程验收与实际研究结果分别保留，Phase22 可基于原固定候选接口独立开展。
