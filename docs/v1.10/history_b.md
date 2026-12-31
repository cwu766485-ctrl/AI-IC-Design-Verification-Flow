# V1.10 公开 RTL 历史样本 B

B 组冻结了四个独立维护的公开项目。每个原始版本均为修复提交的第一父提交。样本覆盖 USB 帧末填充、视频同步、UART 连续帧交接以及 SD 卡初始化。预先根据公开历史、时序行为和独立仿真可行性选择项目，于启动仿真前冻结在 `pin_b.txt`。冻结和验证期间未访问求解器及其输出。曾发布的 V1.6 至 V1.9 样本和更早公开的项目不进入本组。

## 差分结果

表内数字为失败观测点数除以总观测点数。Icarus 对照在同一套隔离下验证第一父提交与修复提交。每个项目的三套激励均由同一份接口规格生成，包含各自独立的参数、随机序列或时序变化。部分边界序列跨三套重复，用于确认每套都覆盖已知故障。

| 公开仓库与上游修复 | 公开原版 | 保留原版 | 压力原版 | 修复版总计 | 现有观察器预检 |
| --- | ---: | ---: | ---: | ---: | --- |
| [no2fpga/no2usb](https://github.com/no2fpga/no2usb/commit/46f81a0ad19176bc90a479d771ce47be27e7be5e) | 21/446 | 38/758 | 55/1128 | 0/2332 | 通过 |
| [Sipeed/TangPrimer-20K-example](https://github.com/Sipeed/TangPrimer-20K-example/commit/e5da52fb619b105ac2287f32b95a705197448f4c) | 235/239 | 447/479 | 922/998 | 0/1716 | 通过 |
| [TimRudy/uart-verilog](https://github.com/TimRudy/uart-verilog/commit/453e51c2eae7aa82e6eaacc436e734d5b44ba34f) | 3/5 | 5/9 | 8/15 | 0/29 | 通过 |
| [ryomuk/TangNanoDCJ11MEM](https://github.com/ryomuk/TangNanoDCJ11MEM/commit/c3d734b86df1db1f6c148492a0a22b58b9d04aff) | 3/30 | 5/30 | 8/60 | 0/120 | pyslang 拒绝声明前引用 |

USB 检查数据时隙和结束标志的逐周期编码，以及填充位不消耗输入。视频同步以不同的水平和垂直极性遍历缩小的光栅，检查跨像素和跨行边界的同步电平及显示使能。UART 在前一帧完成窗口附近发出新起始位，观察两帧的接收顺序、完成事件和错误标志。SD 测试使用独立 SPI 卡端模型，检查 CMD8 的识别结果能否在 CMD55、ACMD41 和重试之间保持，并在复位后切换卡类型。

SD 原始文件在第 92 行引用后续才声明的 `state` 与 `state_l`。Icarus 可以运行原始和修复文件。现有 `tools.v16.precheck` 的 pyslang 12.2.0 路径在展开阶段报告两条 `UsedBeforeDeclared`，因此这个样本保留在四个冻结对象中，而现有预检的通过数为三。现有预检日志保留在 `v16_precheck.log`。前两次启动因外层沙箱限制用户命名空间和执行路径导入冲突失败，已归档。后续使用已有 Bubblewrap 隔离并从正确工作目录启动。

## 重放

在 V1.10 仓库外创建评估目录，以只读方式获取 Git 历史。代码检查第一父关系和每份 RTL 文件的 Git 对象哈希，并以原始字节写入评估目录。运行时使用 Python 3.12、pyslang 12.2.0、Icarus Verilog 12.0 和支持用户命名空间的 Linux Bubblewrap。测试只用纳入清单的 RTL 文件和本地测试平台。仓库外保持完整评估目录，提交或发布时仅引用上游修订。

```bash
PROJECT=/path/to/AICFlow-v1.10
PIN="$PROJECT/docs/v1.10/pin_b.txt"
RUN=$(mktemp -d)
mkdir -p "$RUN/repos"

while read -r uid repo parent fix paths; do
  [[ $uid =~ ^[0-9a-f]{16}$ ]] || continue
  mkdir -p "$RUN/repos/${repo%/*}"
  git -c core.hooksPath=/dev/null clone --bare --single-branch \
    "https://github.com/$repo.git" "$RUN/repos/$repo"
  git --no-replace-objects -C "$RUN/repos/$repo" rev-list --first-parent HEAD |
    rg -x "$fix"
  test "$(git --no-replace-objects -C "$RUN/repos/$repo" rev-parse "$fix^1")" = "$parent"
done < "$PIN"

cd "$RUN"
export PYTHONPATH="$PROJECT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1 GIT_NO_LAZY_FETCH=1
python3 -m tools.v110.history_b "$RUN/repos" "$RUN/data" "$RUN/history_b_checks.json"
mapfile -t ids < <(python3 -c 'import json; print(*json.load(open("data/ids.json")), sep="\n")')
python3 -m tools.v16.precheck "$RUN/data" "${ids[@]}" > "$RUN/v16_precheck.log" 2>&1
```

`history_b_checks.json` 记录 24 次差分模拟的观测长度、失败点数、位宽、RTL 树哈希和观测序列哈希。复现时，现有预检应写出三个通过项目的 `precheck.json` 及 `selection.json`，并为第四个项目返回非零退出码。

这是面向时间行为的小规模定向样本。观察范围限于选定模块的接口及给定场景，未做整板验证、CDC 验证或形式等价证明。公开上游历史可被模型预先接触。冻结避免根据本轮求解结果筛选项目，不能排除模型训练资料曾收录上游历史。
