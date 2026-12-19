# 产品级 mandatory regression

使用可信历史源码归档于新的私有快照中，按实际独立候选源码绑定执行相关项目的已有测试。全程保留原工作树，评估环境与 Agent 隔离。VCS 使用本机已有许可。原始日志、源码和测试数据保留在可信端。

## NMAForge

从产品历史提交 `23715fde` 归档，对三个任务分别覆盖其封签 CCL 源码及高预算 A 组冻结候选。各执行原有顶层 smoke 与 `make ai_run AI_RANDOM_CASES=20 AI_SEED=12345`，保留真实 UVM 检查和终止标记。每项产品快照拥有独立的候选源清单、补丁摘要、日志摘要。

| 任务 | 顶层 smoke | 顶层随机 20 cases | 两阶段 EDA 时间（秒） |
|---|---|---|---:|
| task01 | PASS | PASS | 16.372 |
| task02 | PASS | PASS | 17.177 |
| task03 | PASS | PASS | 16.258 |

CCL 每个候选另行执行原失败 seed、定向、隐藏随机和 mandatory 在内的 124 个配置阶段。顶层验证绑定上述代表性候选源码，其他等价候选需按照源码实际验证范围解读。

## DSM TX

基于 `19d29536` 产品归档，task04 独立候选和 task05 恢复后的干净 RTL 分别在 generic FIFO 与 AMD Vivado 2026.1 真实 XPM 仿真模型上运行。

初次使用单帧以及扩展三帧向量进行产品覆盖时，候选与参考均出现历史 `CDC_FRAME_END` 覆盖监控失败。检查现有 DSM 历史找到可信 DV 后续提交 `af22d2a7f86ccc77ac7a3b9f04e671316a607d0f`。在新的独立评价快照上仅应用该历史覆盖监控修订，支持独立端口接受的 TLAST 边界；保留比较、断言与故障报告。此修订是既有产品 DV 的资格修复，与 Agent 的 RTL 补丁分开。原始失败日志保留。

| 既有测试 | task04 候选 | task05 恢复参考 |
|---|---|---|
| generic 七项 UVM 套件 | PASS | PASS |
| generic reset release | PASS | PASS |
| generic AXI-Lite | PASS | PASS |
| 真 XPM 七项 UVM 套件 | PASS | PASS |
| 真 XPM reset release | PASS | PASS |
| 真 XPM AXI-Lite | PASS | PASS |

两份产品快照均完成预期正向和负向验证、原有 AXI-Lite coverage merge。VCS 版本 V-2023.12-SP1。task05 独立修复后的 FIFO RTL 内容与已验证干净参考文件完全相同，task04 独立候选与先前 Pilot 的补丁内容一致。

## NutShell Cache

基于产品历史 `91ff093` 完整归档，参考使用受信任历史修订，候选使用已冻结的真实独立补丁。候选补丁 SHA 与合格高预算会话中产生的补丁一致，使用相同源码结果进行证据绑定。实际采用已安装的 Ubuntu WSL Native OSS CAD Suite Verilator 5.053、Picker 0.9.0-HEAD-c100874、Toffee 环境。为启动合法本地工具恢复 WSLInterop 的运行期 binfmt 注册。两份私有产品快照使用更小 C++ 输出分组的 Verilator 编译参数降低内存峰值，原 RTL、断言、验证用例保留。第一次内存压力过高的编译中止记录保留。

已完成参考与候选原生构建（各 538 秒）以及 `coherence_regression`（253/254 秒），原有六次仿真、目录 MSHR 验证与合并 coverage 通过。其余原产品目标的实际状态随最终收据更新。
