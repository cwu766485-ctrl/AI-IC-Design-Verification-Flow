# V1.10 单点时序迁移样本 F

F 组在第一次仿真前冻结两项。筛选要求公开第一父版本与修复版本完整可取得，且修复只改变一个时序功能点。未把多处时序改动、纯组合逻辑改动、依赖外部 IP 的设计或缺少可编译原版的候选加入清单。两项入选后均保留。选样期间未访问求解器或其输出。此前曾检索但未入选的公开候选缓存仅用于检索，入选源码按当前锁定的 Git 对象校验和读取。

| 公开项目及修复 | 单点修复 | 公开原版 | 保留原版 | 压力原版 | 修复版总计 | 标准预检 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| [obijuan/open-fpga-verilog-tutorial](https://github.com/obijuan/open-fpga-verilog-tutorial/commit/fa018f45b55aff0c5d277e3b6a6e177e3992264f) | 起始条件去掉一拍延迟。时钟块的状态跳转条件直接用输入，同时删除因此失去读者的中间寄存器及其传递语句 | 24/208 | 44/571 | 116/1515 | 0/2294 | pyslang 展开阻塞 |
| [RedPitaya/RedPitaya-FPGA](https://github.com/RedPitaya/RedPitaya-FPGA/commit/337f4ed0d87263276dac8329fdd715c0c68311ad) | 同步复位分支增加一条保持采集配置位的清零赋值 | 18/59 | 27/110 | 35/206 | 0/375 | 通过 |

表内数字为不匹配点除以观测点。UART 在不同波特率除数下检查接受起始与去忙的时刻、串行帧和传输中扰动。示波器使用较窄的采集地址参数，并在寄存器被置位前后测试复位以及无关地址写入。示波器包有 1,261 行 RTL，含两份同仓未改动的 RTL 辅助模块。检查范围限于控制寄存器的外部总线读写行为。UART 源在数据采样块使用稍后声明的 `state` 和 `IDLE`，pyslang 报告两条 `UsedBeforeDeclared`。原始与修复 Git 源在隔离 Icarus 中可以直接编译运行。标准预检阻塞的原始结果保留在 `v16_precheck.log`。

`cohort_f.json` 记录与 160 份既有或同期公开输入的源码比对及两项之间的交叉比对，无阻塞或待复核项。HWE-bench 的六个登记仓库另按维护者账号核对。代码指纹筛查无法排除模型曾见过公开历史或未登记的移植。

## 重放

使用 Python 3.12、pyslang 12.2.0、Icarus Verilog 12.0 和支持用户命名空间的 Linux Bubblewrap。先把 Icarus 安装前缀的 bin 目录加入 PATH，并把项目根目录和 Python 依赖加入 PYTHONPATH。各版本文件以内置 Git 对象哈希校验和原始字节落盘，测试仅运行本地生成的平台。

```bash
PROJECT=$(pwd)
PIN="$PROJECT/docs/v1.10/pin_f.txt"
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
python3 -m tools.v110.history_f repos data history_f_checks.json
mapfile -t ids < <(python3 -c 'import json; print(*json.load(open("data/ids.json")), sep="\n")')
python3 -m tools.v16.precheck data "${ids[@]}" > v16_precheck.log 2>&1
```

差分命令应通过，第二条 Python 命令应保留一个标准预检通过和一个展开错误，并返回非零状态。另有 13 项离线测试检查冻结清单、Git 字节校验、平台摘要、失败记录和关键边界激励。
