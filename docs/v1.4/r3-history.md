# R3 公开历史缺陷回放

这两项仅用于探索真实修复的可复现性。按来源各保留一次，只有原名呈现。开发者查看了上游差分后设计刺激，没有独立盲测。公开与额外激励不重叠，两组都由同一实验者设计。通过这些刺激只能证明观察到的行为符合给定检查器。若其他测试组使用同一仓库，统计项目数时要合并来源。

## 来源与配置

| 上游修复 | 检查对象 | 父提交 | 适配 |
|---|---|---|---|
| [2019 年的 FIFO 坏帧掩码修复](https://github.com/alexforencich/verilog-axis/commit/ccc15324a6aea80d6790a0f4f4bc125e8d5bfa9c) | [同步 axis_fifo.v](https://github.com/alexforencich/verilog-axis/blob/8e969aa14ce74b66e48099686fb9929ede637c87/rtl/axis_fifo.v) | `8e969aa14ce74b66e48099686fb9929ede637c87` | 固定深度参数、帧模式、四位用户字段、单个有效掩码位、坏帧值及丢弃开关。上游同期异步版本不重复计数。 |
| [2023 年的 RV32E 移位修复](https://github.com/YosysHQ/picorv32/commit/de92ce54e8a3f24f2adc6b5d04de35e4edb873e5) | [picorv32.v](https://github.com/YosysHQ/picorv32/blob/b91af1c87e8bc4ae5b0b438c4ac04400a12b76fb/picorv32.v) | `b91af1c87e8bc4ae5b0b438c4ac04400a12b76fb` | 将顶层配置为 16 个寄存器。上游将一行声明拆为两行，评价侧只在修复版将这两条相邻声明用空格接回同行，保留父版本行号。 |

上游文件分别附 MIT 与 ISC 风格许可，保留原始声明。四个源文件、原始日志、正确 RTL 和标签只在本地管理。参数同时在原始和适配版测试平台中用同样的值覆盖，固定默认值使独立展开顶层时也能看到相同配置。没有删除可疑范围、改写历史缺陷或重写上游修复逻辑。

## 检查器与首次回放

- FIFO 每个场景复位后发送两拍，要求两拍均被接受。只观察帧尾提交后的坏帧状态，契约为末拍用户字段第 2 位。公开组覆盖偶校验的 8 种末拍字段，另一组覆盖奇校验的 8 种，其余位不应影响判定。该设置只测单个有效掩码位。
- RV32E 每次复位后执行立即数装载、左移和存字，核对目的地址和总线上的 32 位写值。公开组使用初值 1 与全部偶数位移量，另一组使用初值 3 与全部奇数位移量。超时、错误写地址或陷入异常都导致回放失败。没有验证其他指令或吞吐量。

| 原始上游和适配版的共同结果 | 公开错误数 | 额外错误数 |
|---|---:|---:|
| FIFO 修复前 | 4/8 | 4/8 |
| FIFO 修复后 | 0/8 | 0/8 |
| RV32E 修复前 | 8/16 | 8/16 |
| RV32E 修复后 | 0/16 | 0/16 |

两个历史样本 × 两种源文件形式 × 故障和修复 × 两组刺激，总计 16 次 Icarus 编译运行。原始与适配版间 96 个对应观测全部相同。上表仅检查数据准备，未计算定位器的命中或自动补丁收益。两个样本均保留在探索组，不参与训练、调参、晋级判定或等预算模型比较。

## 复现

在隔离的资料准备阶段，从上述仓库按 `tools/v14r3/history.py` 中 PINS 的提交与相对路径只读获取四个原始文件。每个文件名为其完整提交哈希加 `.v`。将 AICFLOW_R3_HISTORY 设为仅本人可读的缓存目录，original 会核对四个 SHA-256。预测进程不能挂载此目录或导入该生成器。以下命令只作评价端的离线历史对照，需 Python 3.12 和 Icarus 12。

```bash
umask 077
python -B -m pytest -q tests/test_v14r3_history.py
python -B - <<'PY'
from pathlib import Path
import tempfile
from tools.v14r3.history import cases, original
from tools.v12.transfer.simulate import run_sv

root = Path(tempfile.mkdtemp(prefix="history-"))
for case in cases():
    top = case["top"]
    for split in ("", "hidden_"):
        expected = case[split+"expected"]
        for side in ("rtl", "clean"):
            raw = original(top, side=="clean")
            outputs = []
            for variant, code in (("upstream",raw), ("adapted",case[side])):
                run = run_sv(code, case[split+"bench"], root/top/(split+side)/variant)
                assert run["ok"]
                rows = run["stdout"].splitlines()
                assert len(rows)==len(expected)
                assert all(x.split()[:2]==["OBS",str(i)] for i,x in enumerate(rows))
                outputs.append([int(x.split()[2],2) for x in rows])
            assert outputs[0]==outputs[1]
            misses = sum(x!=y for x,y in zip(expected,outputs[0],strict=True))
            assert (misses==0)==(side=="clean")
            print(top, split+side, misses, len(expected))
PY
```
