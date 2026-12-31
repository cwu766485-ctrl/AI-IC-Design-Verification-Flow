# 冻结后注入时序鲁棒性挑战

这批数据是独立的 **injected-temporal** 挑战。三个已公开的上游 RTL 项目分别注入一个对齐错误。它们仅用于补充迁移评估，不计入自然缺陷、历史修复或主评估的分母。选取时检查了已公布的 V1.10 项目、开发项目、既往公开仓库和 HWE 仓库的所有者。没有调用求解器，也没有依据求解结果筛除案例。Tiny Tapeout 的工厂测试 RTL 与先前 no2fpga/no2usb 的 USB RTL 均署名 Sylvain Munaut。两个仓库的所有者不同，所有权校验不涉及个别贡献者。

| 独立上游项目 | 人工注入 | 公开、私有、压力检查点 | 注入版本不匹配数 |
|---|---|---:|---:|
| Tiny Tapeout 8 Factory Test | 专用输出的计数路径延后一拍 | 92 / 163 / 375 | 76 / 143 / 351 |
| Nandland Memory | 单端口 RAM 读数据延后一拍，读有效信号时序不变 | 56 / 107 / 199 | 50 / 105 / 197 |
| Tomas Fryza Verilog Examples | 按键触发旁路已寄存的去抖判定，提前一拍发出脉冲 | 345 / 713 / 1212 | 12 / 24 / 40 |

- Factory Test 的预期值来自独立的复位、计数和模式切换模型，压力集跨过 8 位回卷。[固定上游源码](https://github.com/TinyTapeout/tt08-factory-test/blob/2107fdb9fe4535da53beaab44d8f5b08afa2147b/src/tt_um_factory_test.v) · [功能说明](https://www.tinytapeout.com/chips/tt08/tt_um_factory_test)
- RAM 用独立的地址字典生成预期值，先读取旧值再提交同地址写入。三个划分使用不同位宽、深度和独立随机种子。[固定上游源码](https://github.com/nandland/memory/blob/d14c32092008485eba80e8976d9e8f49ff82936c/Verilog/source/RAM_1Port.v)
- 去抖测试用采样历史生成稳定值与上升脉冲，覆盖短反弹、稳定高低段和复位中断。不同划分采用不同随机种子及刺激长度。[固定上游源码](https://github.com/tomas-fryza/verilog-examples/blob/2e30aa4fe0508307c1b58ebee6699b7d34d4c507/examples/_solutions/lab6-debounce/debounce.v)

三种注入均修改实际 DUT 文件并保留上游接口。`data/<id>/public` 保存注入版本和公开检查器，`private` 与 `stress` 保存各自的检查器。未经修改的上游 RTL 放在 `private/rtl` 作为评估参考。`data/export/projects.json` 记录参考提交、上游 blob、注入名称和许可证，使用 `reference` 表示上游提交。`upstream/pins.json` 记录全部源码及许可证的 Git 对象。

`freeze.json` 在任何仿真之前记录了数据、生成器、上游来源和所有权清单的哈希。V1.6 严格预检生成的 `precheck.json` 和 `selection.json` 是单独的检查结果，未纳入冻结输入清单。`checks.json` 记录三个划分的 Icarus 端到端对照、输出宽度、哈希和预检结果。三份原始 RTL 在全部九个划分均无不匹配，三个注入版本在全部划分均出现不匹配，三个案例均通过 V1.6 严格预检。所有冻结案例均保留。
