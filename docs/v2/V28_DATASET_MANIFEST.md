# V2.8 案例登记

登记 17 个 DEVELOPMENT、18 个 VALIDATION、1 个 INFRASTRUCTURE_ONLY，BLIND_TEST 为 0。已见 RTL-Repair、WB2AXIP、Ibex、CVA6 及本地 FIFO 十变体保留在开发组。CVA6 #3107 保留原镜像下载失败记录。

本轮用本地 RTL-Repair 71e1afc 快照的 CirFix 原始台架核对 16 个变体，12 个满足参考通过且故障版出现功能失配。具体源码、台架摘要、未复现及基础设施异常均逐例保留。这些变体来自同一基准合集，无法从现有来源证明未参与历史研发，也未建立供模型使用的同口径公共台架，归 VALIDATION。不同变体的数量不能据此推出独立项目数或独立故障数。

Foundation 与 MCDF 在此前阶段使用正常实现进行注册输出 FIFO 的台架资格检查，参考实现已作为开发测试输入被接触，没有具体故障补丁对照，保留为接口迁移验证。当前 show-ahead FIFO 修复器不覆盖这两个注册输出接口。

[完整案例登记](results/v28/case-registry.json) · [CirFix 原始资格回执](results/v28/cirfix-qualification.json) · [Foundation 和 MCDF 回执](results/fifo-roadmap/project-qualification.json)
