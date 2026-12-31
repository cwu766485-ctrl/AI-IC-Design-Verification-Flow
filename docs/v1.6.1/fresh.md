# V1.6.1 新开源工程的独立预检

五份 RTL 摘录都来自公开仓库，每份冻结一个上游提交及其直接第一父提交。顺序在首次仿真前固定，代码按 Git 对象原样读取，无本地故障注入、兼容转换或参考补丁拼接。每题用同一份独立编写的激励分别模拟两个版本，再换一份参数或时序不同的保留激励做同样检查。每个原始版本在两侧均有失败，每个上游版本在两侧均零失配。

**主组固定为 1、2、4**，分别来自三位维护方。第 3 题是串口协议位序变更，与第 2 题同一维护方。第 5 题的项目在 V1.4 R3 曾进行过另一处位移故障的离线分析。两题保留为补充样本。五个项目均未进入 V1.4 R5、R6 或 V1.6 R4 的真实配对样本。部分维护方在历史研究的其他仓库中出现过，不能视为五个全新组织。

下表为父版本的失败检查点数除以总检查点数。位宽按公开和追加两侧分别报告。每个缺陷只计一次，检查点不能当成独立项目或修复成功数。

| 编号和上游提交 | RTL 文件 / 行 | 公开失配 | 追加失配 | 位宽 |
|---|---:|---:|---:|---:|
| 1 [pulp-platform/common_cells](https://github.com/pulp-platform/common_cells/commit/554ebbcdd3d4d55f9d94dbee47f957af93a835a8) | 2 / 126 | 24/48 | 48/96 | 5 → 8 |
| 2 [alexforencich/verilog-wishbone](https://github.com/alexforencich/verilog-wishbone/commit/f47ef6245cc7f0c99ed0f86d5fc7f93a2d7a5a0e) | 1 / 560 | 20/20 | 33/33 | 5 → 9 |
| 3 [alexforencich/verilog-uart](https://github.com/alexforencich/verilog-uart/commit/db0017a22c57731d69a4a2844bc1e4f3f36abd10) | 3 / 366 | 24/24 | 48/48 | 18 → 16 |
| 4 [stffrdhrn/sdram-controller](https://github.com/stffrdhrn/sdram-controller/commit/cd6c4c511fae5f5f4df1e234037a40dde9b6b7ab) | 1 / 408 | 16/32 | 32/64 | 18 → 18 |
| 5 [YosysHQ/picorv32](https://github.com/YosysHQ/picorv32/commit/7b6aa21f344c0482cb3f88b44bb47230bbf23882) | 1 / 2,956 | 8/51 | 14/258 | 3 → 3 |

## 范围与限制

1. 计数器从顶层进入子模块，分别在 4 与 7 位模式核对上溢、下溢、暂停、清零、加载及溢出保持。不覆盖所有增减步长和非粘性模式。
2. 流接口到 Wishbone 的读报文包含单字与多字访问，测试台改变地址、长度、响应等待周期及下游数据宽度。核对读阶段的字节选通和读写方向。写通路、错误重试、读数据顺序与所有未对齐地址没有穷举。
3. 串口由外部串行激励和独立采样同时核对发送与接收，避免发送端和接收端同时反序而在回环中抵消。追加组改变数据位数与分频。不覆盖所有过载、畸形帧和波特率偏差。
4. SDRAM 在初始化完成后交替请求读和写，检查激活与列命令时的地址、片选所在的存储体和命令位，改变列宽、行、存储体和列号。没有接整颗存储器行为模型，也未验证刷新调度和数据返回。
5. 只例化除法协处理器，对四种除法及余数请求在早期或后期插入复位，核对等待、完成和写回使能的撤销。未验证完整处理器和算术结果。文件内还包含与本题无关的模块及上游形式化选项改动。

每份激励均从公开行为契约计算期望值，不在测试台读取内部层次或调用参考 RTL。设计者知道上游修复，公开及追加激励共享构造逻辑。追加组对求解端隐藏，无法视为第三方独立盲测。用于验收的工作目录只应挂载原始公开输入，生成器、保留激励、项目清单和修复侧源码均应留在评价端。首次预检已核对 V1.5 插桩前后的公开输出完全相同。

## 离线重建

令 REPOS 指向按 owner/repo 排列的公开 Git 镜像根目录。每个镜像应保留上表指定提交及父提交。使用 Python 3.12、pyslang 12.2、Icarus 12.0、bubblewrap 和全新私有输出目录。从研究仓库根目录执行，命令不会启动模型或调用新求解策略。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v161.fresh "$REPOS" "$RUN/tasks"
python -B -m tools.v16.precheck "$RUN/tasks" 1 2 3 4 5
python -B -m pytest -q tests/test_v161_fresh.py
(cd "$RUN/tasks" && sha256sum export/projects.json {1,2,3,4,5}/precheck.json)
```

首次预检的项目清单与逐项回执摘要如下。历史回执不含运行时长。每份回执绑定两侧原版和修复版的源码摘要、输出摘要、位宽与检查点，以及原始公开仿真和基线提要。单元测试还固定十组输入清单与测试台组合摘要，验证项目去重、生成顺序、保留数据隔离与拒绝错误提交。

```text
8a4201a46efb5794cdc414cf64db4f626adc125dbc0cf806a3c4ba061d9c79df  export/projects.json
6ac6e8e1f67c470abc14d779c37afd98b3b7035a3b6363d018507b6f93d097f8  1/precheck.json
801d55a54823a392afc82d01fbdedd1fd4f189edd87e45f09f8209e8151688b1  2/precheck.json
1d20fc2b2ce1f6ecab852628c9705a543785ceb7754de67baee2759ae1bcb6a7  3/precheck.json
f02b36beca9a47327d42860f4ad4ed924539f40788332ea41b56b84a1b740813  4/precheck.json
94a59af788fdb61ed8f0b66a20d69d4c33632818365c82dc397819daa801c915  5/precheck.json
```
