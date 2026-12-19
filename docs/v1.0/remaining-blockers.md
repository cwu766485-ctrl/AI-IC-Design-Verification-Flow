# V1.0 剩余阻塞与解除路径

本轮已实际完成六个任务共 78 次独立 Codex 会话和原始失败复现，详见 [六任务矩阵](campaign-report.md)。当前发布条件仍有以下限制。

| 项目 | 状态 | 证据与解除路径 |
|---|---|---|
| 真正独立 Agent execution / isolation | PASS | 78 个新 session ID，78 次隔离探针与真实 VCS 失败复现 |
| 六任务独立诊断 | PASS | 各任务均有合格 A/B 独立诊断，56/56 合格执行通过语义审查 |
| 历史严格根因评分 | 保留原始评分 | 使用独立冻结的私有语义评审补充严格标签评分，原精确答案无需改写 |
| Token 逐请求硬预算 | BLOCKED | CLI 仅在回合结束报告 Token，19 次主实验超限并作废；需要具备逐请求最大输出和累计预算控制的模型接口，或在既有 CLI 的实际报告机制上继续改进 |
| 原计划 36 次对照 | PASS（实际运行）；NOT_COMPARABLE（10 对） | 36/36 完成，8 对同时满足原定预算。统一高预算队列 18 对合格，覆盖六任务各三次重复，保留三组技术失效原记录 |
| 完整候选验证 | PASS（挑战范围） | 六任务 55/56 合格执行获得实际回归与语义审查通过，另有一项只诊断未生成补丁 |
| NMAForge 顶层产品回归 | FAIL（历史 coverage gate） | 三候选通过顶层 smoke、随机、CNM、预检查、非 CNM、DMA、aggregate UVM 与 X-prop；干净参考和候选均在既有 focused compute 覆盖门禁得到 80%，需补充真实测试激励 |
| DSM TX UVM / XPM | PASS | 产品参考与候选在原有 generic/XPM 套件、reset release、AXI-Lite 全部通过，历史 DV 资格修订及失败均留存 |
| NutShell 全产品门禁 | 进行中 | 原生 Verilator、coherence regression、Picker/Toffee、AXI Python 回归及 stress 已通过，完整组合门禁尚待收据 |
| 首次内部错误周期准确度、成本 | UNKNOWN | 缺乏可信周期真值与实际货币成本遥测 |
| 多轮 3/5 修复上限效果、15 个 Extended 任务 | NOT_RUN | 保留现有六任务基准，新任务与多轮效果研究需单独设计 |
| 研究结论 | NOT_COMPARABLE（总体） | 六个独立缺陷，原低预算部分超限，高预算 18 对支持描述性对照，无组别优越性结论 |
| 正式 Release / v1.0.0 Tag | BLOCKED | 结合实际 EDA 评价收据与完整发布条件判定 |

语义等价评审由可信工程评价者完成，后续可开展独立复核和周期真值标注。保留失败、超预算、无补丁和证据引用错误记录。原始答案、RTL、候选与详细日志仅在私有工件目录保存。
