# V1.1 技术架构

AICFlow 是单 Agent、可信确定性分析和独立回归组成的 RTL Debugging 系统。
公开任务来自封签的 RTL/DV、编译上下文、设计规范、原故障日志及可用 VCD。
私有 evaluator 持有参考源码、评分键和隐藏回归，模型进程仅得到公开输入。

```mermaid
flowchart TD
    I[公开封签 RTL DV 规范 日志 VCD] --> L[日志解析和精确证据索引]
    I --> AST[pyslang elaborated AST]
    AST --> G[层次信号依赖图]
    I --> W[四态波形和独立时钟映射]
    L --> S[失败事件]
    G --> T[有界时序反向切片]
    W --> T
    S --> T
    T --> R[可疑源位置排序]
    R --> B[预算约束增量证据选择]
    L --> B
    W --> B
    B --> A[独立单 Agent]
    A --> V[公开回归与候选提交]
    V --> A
    V --> F[冻结诊断和 RTL patch]
    F --> E[独立隐藏回归及语义审核]
```

## 核心接口

| 功能 | 实现 |
|---|---|
| Provider usage 和工具流记录 | `runtime/telemetry.py`, `runtime/profiling.py` |
| 日志分类、重复归并与原文引用 | `runtime/evidence/` |
| 实际编译 manifest 与 elaborated AST | `runtime/hardware/compile_manifest.py`, `rtl_ast.py` |
| 依赖图与层次索引 | `runtime/hardware/signal_dependency.py`, `graph_store.py` |
| 内容寻址图缓存 | `runtime/hardware/graph_cache.py` |
| VCD、独立时钟映射及协议检查 | `runtime/waveform/` |
| 反向切片与排序 | `runtime/localization/` |
| 贪心预算选择 | `runtime/evidence/context_budget.py` |
| C/D 可信查询、候选验证与提交 | `runtime/basic_debug.py`, `hardware_debug.py`, `hardware_gateway.py` |
| 独立实验、软预算 gate | `runtime/agent_launcher.py`, `runtime/phase9.py` |
| 封签冻结及私有验证 | `independent_blind_debug.py`, `runtime/campaign_evaluator.py` |

## 算法和可观测性

信号依赖关系采用从驱动者到被驱动者的有向边，保留 source span、
DATA/CONTROL/SEQUENTIAL/PORT/RESET/ENABLE/MEMORY/UNKNOWN 类型，以及
可取得的 bit/part select 信息。时序切片使用
(signal, bit range, observed time, sample phase, clock domain)，
通过实际可确认的时钟边沿反向传播。对无法唯一确定的多驱动、CDC、
delta-region、动态 memory 和 X/Z，保留不确定关系或静态降级。
此次 CLI 缓存验证的对象是 elaborated AST 派生的标准化构造索引、
编译诊断与完整图，key 包含宏、参数、编译命令、source/include hash、
pyslang 版本及分析实现 hash。 live pyslang 内存对象每次构建时
由解析器持有。

排序函数采用归一化的五项初始权重：

`S = 0.25 D + 0.25 T + 0.20 A + 0.15 F + 0.15 P`

D 由最小结构距离 `1/(1+depth)` 得到；T 表示时序关系可观察且
没有不确定证据；A 表示与公开故障信号相关；F 表示明确对齐的公开
通过/失败行为差异；P 表示已观察到的协议违规关联。后四项为 0/1，
缺少证据的分量取零，原因保存在图与证据中。开发集得分只使用公开
输入，独立私有标注在 rank freeze 后用于 Top-k、MRR、召回率及搜索
空间评价。

预算选择对第 i 项证据估计成本 c(i) 为紧凑 JSON UTF-8 字节数，
效用 r(i) 取日志严重程度、来源排序分或证据类型配置。优先保留基础
失败与必要规格，迭代选择最大正边际效用/c(i)，其中冗余惩罚基于已选
证据特征集合的 Jaccard 相似度，固定惩罚系数 0.2。选包的完整序列化
估计受层级上限制约，哈希去重实现增量查询，精确引用从冻结原文生成。
模型的真实累计预算由 provider usage 资格判定，独立于此本地估计。

## 实验配置

详细实验预登记及门禁见 [experiment-design.md](experiment-design.md)。
公开输入、底层模型、工具/仿真预算与 evaluator 统一，四组的额外信息
处理能力按预登记方案启用。完整图以及私有根因均只保存在可信侧。
