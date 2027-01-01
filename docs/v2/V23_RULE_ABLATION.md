# V2.3 V1.9 贡献度

当轮冻结 V1.9 生成 1,861 份提案。按编辑约束应用后有 1,844 份唯一结果、16 份重复、1 份不符合编辑约束。R1 固定三槽，B 用 1 槽，C 用 3 槽。C 先遇到一份超编辑约束的规则提案，另一份规则提案编译失败。模型候选在 B 和 C 分别占第 1 和第 2 槽，补丁哈希一致，公开与独立评测均通过。C 保留相同的 307,144 token 和两次模型阶段，额外 3 次公开验证预算事件，规则生成耗时 1.075 秒。两份入槽规则提案中 1 份进入编译且失败，公开或独立成功为零，规则选中率为 0/1 次病例选择。全生成池只复算候选身份，编译和独立通过率无可用分母。 [实验清单](results/v23/experiments.json) · [候选 CSV](results/v23/candidates.csv)

有限成本的完整 V1.9 搜索已有开发集证据。WB2AXIP 本轮在 Icarus 和 VCS 各用存档模型提案重放三组，规则源完整搜索运行 24 个候选，未得到成功补丁。历史 Ibex #907 规则源的完整搜索同样为 24 次尝试零成功。没有观察到规则候选独立解决模型未解决的病例，或减少模型调用。 [历史 Ibex 规则回执](results/hwe-ibex-pr907-probe-v19-summary.json) · [WB2AXIP 开发集回放](development-comparison.md)

| V1.9 能力 | 建议 | 当前依据 |
| --- | --- | --- |
| RTL parsing | KEEP | 当前证据及 Checker 均实际依赖 elaboration |
| Dependency extraction | KEEP | F2 实际生成有源代码位置的依赖证据 |
| Backward slicing | KEEP | F2 使用既有图查询限定提取范围 |
| Waveform analysis | KEEP | 实际定位 WB2AXIP 背压和 AXI 适配器传输失败 |
| Checker localization | OPTIONAL | 局部开发样本支持定位，独立修复收益待测 |
| Rule-based candidate generation | OPTIONAL | 固定预算开发样本未见独立收益，保留冻结版本作复现与扩样 |
| Candidate ranking | INSUFFICIENT_EVIDENCE | 尚无独立排序消融 |
