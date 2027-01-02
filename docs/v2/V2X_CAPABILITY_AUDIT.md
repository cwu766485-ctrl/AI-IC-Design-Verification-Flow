# AICFlow V2.x 能力审计

基线为 3def459，继承 V2.3 的 208e50a 与 V2.4 的 697b123。状态以可追溯的最高覆盖级别标注。实验验证的范围见同一行。

| 版本 | 能力 | 状态 | 证据范围 |
| --- | --- | --- | --- |
| 2.3 | Native Codex baseline | EXPERIMENTALLY_VALIDATED | Ibex #907 R2 及本轮 FIFO 四臂，均为已见案例 |
| 2.3 | 规则通道消融 | EXPERIMENTALLY_VALIDATED | Ibex、WB2AXIP 的已见对照，混合组复用模型候选 |
| 2.3 | F0/F1/F2 反馈消融 | EXPERIMENTALLY_VALIDATED | Ibex 单案例，F2 首轮超预算，复测通过 |
| 2.3 | 实验编排、预算与记录 | INTEGRATION_TESTED | 原生及双模型实际 CLI、守卫、封存、HWE |
| 2.4 | 接口、Ready/Valid、FIFO、Reset、FSM、位宽、组合、参数 Checker | INTEGRATION_TESTED | 54 项专测；其中 Ready/Valid 等实测已见 RTL |
| 2.4 | Checker 精度与召回 | UNIT_TESTED | 基础分类样本 TP 20、TN 23、FP 0、FN 0、覆盖不足 5 |
| 2.4 | 正确候选保留 | EXPERIMENTALLY_VALIDATED | Ibex 历史配对已知正确 2/2 保留，错误 1/1 仍放行 |
| 2.5 | 自动验证计划、18 项义务 | EXPERIMENTALLY_VALIDATED | 深度 3 的 show-ahead FIFO，双仿真器 |
| 2.5 | 接口提取与绑定 | PARTIAL | pyslang 验证已声明端口、存储深度、复位和可选状态信号；协议含义依赖显式契约 |
| 2.6 | 公共失败反馈、修复循环、候选封存 | EXPERIMENTALLY_VALIDATED | 读指针回卷实修 1 次，14,135 token，双仿真器独立评分 |
| 2.6 | 首个观测失配 | INTEGRATION_TESTED | 含周期、信号、期望/实际及部分依赖来源，定位能力受公共观测和切片限制 |
| 2.7 | 同义务紧凑采样 | EXPERIMENTALLY_VALIDATED | 单谱系十变体，两仿真器历史一致；Icarus 三次复核 |
| 2.7 | Token 与端到端成本 | PARTIAL | 分别计量冷暖、工具和模型成本；尚无跨项目成本优势证据 |
| 2.8 | 四臂实验与冻结评分 | INTEGRATION_TESTED | 已见 FIFO 真实模型对照；12 个 CirFix 变体完成资格 |
| 2.8 | 项目隔离正式盲评 | NOT_IMPLEMENTED | 当前登记合格盲评项目和候选均为 0 |
| 2.9 | 公共缓存及离线复算 | INTEGRATION_TESTED | 单 RTL 双文件 Icarus 范围，校验命中及污染回退 |

[历史 V2.3–V2.4 研究报告](V23_V24_RESEARCH_SUMMARY_CN.md) · [FIFO 历史与边界](V25_V29_FIFO_ROADMAP.md)
