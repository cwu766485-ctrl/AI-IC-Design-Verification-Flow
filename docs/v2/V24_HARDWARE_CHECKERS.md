# V2.4 硬件 Checker

runtime/hardware_checkers 含静态检查、显式采样契约和候选放行逻辑。静态前端复用 pyslang、编译 manifest 和依赖图。动态前端用 Icarus 或 VCS 生成 VCD，由既有钟域及波形组件提取已确认上升沿前的信号。时钟、复位、接受事件、边界行为和合法迁移由台架显式配置。

| 类别 | 已验证的实现 | 待覆盖 |
| --- | --- | --- |
| Interface | 展开后端口方向、宽度、符号和类型变化 | 信号角色、耦合及复杂接口类型的行为 |
| Ready/Valid | 背压下保持 valid 和载荷，核对接受顺序、重复与丢失 | 依赖与事务的自动识别 |
| FIFO | 单钟域接受计数、容量、空满、同拍进出及可选指针 | 异步 FIFO 和其他指针编码 |
| Reset | 复位后初始化字段，Ibex 待处理请求清除 | 长序列恢复与复位协议推断 |
| FSM | 公开状态和触发条件下的非法、允许和缺失迁移 | 全状态可达性 |
| Width/Signedness | 位宽、截断、隐式扩展、符号和部分常量诊断 | 动态算术溢出的证明 |
| Combinational | Latch、多驱动和信号级组合环风险 | 精确按位、带路径条件的组合证明 |
| Parameterization | 支持配置的展开扫描和索引风险 | 任意参数范围与行为证明 |

每条记录含规则 ID、状态、严重度、源位置、证据、说明和假设。模拟反例、明确的冻结端口不兼容和编译失败可以拒绝候选。组合环、位宽和索引等风险告警随候选保留。无反例的有限波形记为 INCONCLUSIVE 并保留实际检查次数。框架含 STATIC_WARNING、SIMULATION_VIOLATION、FORMAL_COUNTEREXAMPLE、PROVEN、INCONCLUSIVE、NOT_APPLICABLE 和 TOOL_UNAVAILABLE。本轮使用两套模拟器，WB2AXIP 的 VCS SVA 与 VCD 结果交叉验证。Formal 与 Verilator 未运行。
