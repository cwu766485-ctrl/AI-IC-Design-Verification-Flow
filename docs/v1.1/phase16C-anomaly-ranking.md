# Phase 16C 特异性与异常感知排序

实现位于 `runtime/localization/advanced_ranking.py` 和 `runtime/waveform/anomaly.py`。
R6/R7 与原 R0–R5 一起在固定 R5 source span 集合上比较。

R6 从 elaborated 图计算每个信号的唯一扇出目标数、候选出现次数、目标模块/实例范围数。
对高扇出与公共支持采用归一化，使用同候选的最大可识别局部特异性，避免公共 clock/reset/enable
直接被删掉；条件控制与 assignment 目标层次匹配时保留相应奖励。种子锥 Jaccard 交并比 ≥0.75
时归入一个连通组，独立支持按组数计，避免相似症状反复投票。
权重固定为 distance .25、specificity .25、normalized independent support .20、local control .15、
module specificity .10、seed .05；没有按任务修改权重。

R7 仅从明确发布的协议违规、对齐参考首次差异、公开故障显式信号与具有封签公开证据引用的
采样不变量产生正异常信息。异常直接信号与种子路径关联分别赋权；时间距离使用对应切片的
真实观测窗口归一化，动态可信度来源于可确认路径。普通执行、普通 FSM 迁移、无限定 stall 和
缺失波形不会被推断为内部根因。当前六任务没有形成可归属于候选的正异常记录，R7 实际全部回退 R6。

`anomaly_contracts` 支持显式采样更新（加法或源数据、enable、reset）、合法 FSM 转移、
最大事务进展/停顿周期、同域已知地址和已声明读延迟的 memory RAW；FIFO occupancy、
ready-valid 稳定性和 pipeline latency 复用现有 protocol checker。配置需提供封签公开
`evidence` 的 path/start_line/end_line。未知状态、竞争地址、异域时钟或无声明期望时保守。
合成 RTL elaboration 与明确采样 witness 验证这些合同；未将合成 witness 当作真实 VCS 波形。

最终效果见 [Phase 16F](phase16F-ablation.md)。对真实公共控制根因的降权仍可能是负面，
特别是在无波形超时场景；本轮保留实际结果，未调整已登记权重。
