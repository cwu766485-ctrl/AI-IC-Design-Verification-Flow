# 单级输出采样正对照

本组是预先冻结的人工注入正对照，限定为从公开 RTL 中移除一级有用的输出寄存器。每项保留同一时钟和产生原寄存器输入的逻辑，每个 DUT 只有一处概念上的时序改动。四个项目分别属于四个新所有者。已检查公开历史、HWE、V1.10 A/B/C/D 及前一注入组的所有权。本组单独报告，不与自然缺陷或其他注入组汇总，也不作为单级采样以外的证据。

| 项目 | 移除的级 | 公开、私有、压力检查点 | 注入版本不匹配数 |
|---|---|---:|---:|
| RealDigital VivadoIP | PWM 比较结果的输出采样 | 56 / 199 / 374 | 12 / 30 / 56 |
| Samuel Powell Verilog Basics | 多级采样队列的可见末级 | 77 / 149 / 319 | 65 / 129 / 271 |
| Rom Barak FIR Filter | 十六路乘积求和的发布寄存器 | 61 / 113 / 227 | 58 / 109 / 221 |
| INTI SPI IP Core | SPI 串行时钟的输出寄存器 | 73 / 169 / 298 | 50 / 128 / 242 |

- PWM 检查器按每个边沿之前的计数预测比较结果，分开覆盖使能、复位和回卷。[上游源码](https://github.com/RealDigitalOrg/VivadoIP/blob/4e11eaa2e049959d3da1ca34acaec6d25af54e99/axi_pwm_1.0/hdl/pwm_core.v)
- 采样队列检查器用定长软件队列计算延迟，三个划分独立改变位宽、级数和随机序列。[上游源码](https://github.com/s-bear/verilog-basics/blob/cefc07d3bf2ce3878691c97f9a8e7f765d102ee1/synchronizer.v)
- FIR 检查器用独立的有符号点积模型和一拍结果历史计算输出，改变输入向量和系数。上游 README 明确允许学术和教育使用及注明出处后的修改。[上游源码](https://github.com/rombarak/FIR-Filter/blob/0a77e8465b815fb6cc319949d967473edcf826a/Verilog_Code/fir16_mac_core.v)
- SPI 检查器根据事务启动、每位两个半边沿及 CPOL 计算可见串行时钟，改变传输宽度和模式。注入版用原 FSM 计算原串行时钟寄存器的下一值，替代对该寄存器的读取。上游源码的 Latin-1 字节保存在参考侧，注入版注释转换为 UTF-8。[上游源码](https://github.com/INTI-CMNB/SPI_IP_Core/blob/3b3185281b27794a0ede76c04133457289510d3f/spi_master.v)

`data` 遵循同样的公开、私有、压力及参考 RTL 布局。各划分使用独立确定性种子。`upstream/pins.json` 保存全部来源及 Git blob 标识。`freeze.json` 在首次仿真前锁定四个案例、脚本、上游文件与排除清单。在临时副本执行预检，冻结数据没有被回写。`checks/checks.json` 和各案例的 V1.6 收据独立保存。

四份原始 RTL 在十二个划分全部匹配，四个注入版本在十二个划分均有不匹配。四个案例都通过 V1.6 严格预检并完整保留。没有运行或读取任何求解器结果，也没有根据结果更换案例。
