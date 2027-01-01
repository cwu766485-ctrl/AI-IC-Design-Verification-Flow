# V2.4 Checker 验证

pyslang 12.2.0、pyvcd 0.5.2、Icarus Verilog 12.0 和 VCS V-2023.12-SP1。54 项独立 Checker 测试通过，全仓 516 项通过。接口、位宽、组合逻辑和参数使用 SystemVerilog 小样本展开。动态 Checker 单测使用显式周期样本，开发案例重复执行两套实际 RTL 仿真。

| 基础分类样本 | TP | FP | TN | FN | 覆盖不足 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Interface | 4 | 0 | 2 | 0 | 0 |
| Ready/Valid 稳定性 | 2 | 0 | 2 | 0 | 2 |
| FIFO 容量与状态 | 3 | 0 | 3 | 0 | 0 |
| Reset | 1 | 0 | 3 | 0 | 2 |
| FSM | 2 | 0 | 3 | 0 | 1 |
| Width/Signedness | 3 | 0 | 3 | 0 | 0 |
| Combinational | 3 | 0 | 3 | 0 | 0 |
| Parameterization | 2 | 0 | 4 | 0 | 0 |
| 合计 | 20 | 0 | 23 | 0 | 5 |

基础样本的 Precision、Recall 和 F1 均为 1.00，分母分别为 20、20 和可判定的精确率与召回率。静态 TP 表示命中预期风险诊断。另有一个 FIFO 指针用例同时验证正确环绕和错误指针，五个有序传输用例覆盖正常、重复、丢失、观测窗未结束及未知输出。未结束或未知样本单列。该样本集不能用于估计跨项目误报率。

Ibex 的 VCS 首跑因编译默认 timescale 不一致失败，补齐统一 timescale 后故障和参考控制均可运行。有效开发回放中未观察到独立已知正确候选被硬门槛拒绝。 [执行回执](results/v24/execution-notes.json)

    ./aicflow guard -- python -m pytest -q tests/test_v24_hardware_checkers.py
    ./aicflow guard -- python -m pytest -q
