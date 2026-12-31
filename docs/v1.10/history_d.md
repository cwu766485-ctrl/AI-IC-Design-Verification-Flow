# V1.10 独立复现历史样本 D

D 组在仿真前冻结三个项目，各自来自不同的 N–Z 维护者账号。针对可从公开历史复核的单时钟 RTL 故障定向选样，以提交的第一父节点为原始版本。复用了上轮检索但未选用的一份公开 Git 缓存，新建工作目录并对 Git 对象重新验哈希。未访问求解器或依据求解结果筛选项目。冻结后未替换或删减项目。

## 测试与预检

| 公开项目及上游修复 | 公开原版 | 保留原版 | 压力原版 | 修复版合计 | 标准预检 |
| --- | ---: | ---: | ---: | ---: | --- |
| [nand2mario/snestang](https://github.com/nand2mario/snestang/commit/620ab26ed4d1d8d6dadb0e6a178fce200378fcf9) | 15/102 | 31/210 | 65/450 | 0/762 | 通过 |
| [svofski/vector06cc](https://github.com/svofski/vector06cc/commit/74865bf88e3dec1dcd46a1c590c4960abf22a664) | 编译阻塞 | 编译阻塞 | 编译阻塞 | 编译阻塞 | 展开失败 |
| [Wissance/QuickSPI](https://github.com/Wissance/QuickSPI/commit/d82244f519c06158797126ff4f7e82eee3bc065a) | 123/224 | 160/504 | 448/1238 | 0/1966 | 通过 |

表格记录不匹配数和观测总数。SDRAM 平台在行激活和列写入之间改变地址、写数据和访问宽度，核对列写入使用先前接受的同一请求。SPI 平台在复位后和连续事务中轮换读写，改变参数、片选和发出时机，核对传输长度、读回数据及完成脉冲。定时器平台使用二进制模式 2，检查不同除数及计数禁止区间的输出低脉冲。

定时器两版都用非 ANSI 端口声明合写 `value` 与连续驱动。Icarus 拒绝该写法，pyslang 的标准路径报告 `DisallowedPortDefault` 和五条 `UsedBeforeDeclared`。保留原始文件和六次编译失败。另在临时包中把这条共同声明拆为声明及连续赋值，同样使用隔离 Icarus。三个测试平台上的原始版分别有 26/76、59/343、143/967 个不匹配，修复版共 1386 个观测为零不匹配。此结果单独保存在 `history_d_compatibility.json`，适配前后文件哈希随行记录。

`cohort_d.json` 记录与此前 148 份公开输入的源码重合检查，以及三个新项目的三次两两检查。无阻塞或待复核对。六个 HWE-bench 仓库另核对维护者账号。相似性筛查覆盖文件与归一化 RTL 模块，无法排除公开历史出现在训练语料中。各测试仅覆盖选定组件及接口事件，未执行整板或通用协议验证。

## 重放

从仓库根目录运行以下命令。使用 Python 3.12、pyslang 12.2.0、Icarus Verilog 12.0 和支持用户命名空间的 Linux Bubblewrap。将 Icarus 前缀的 bin 目录加入 PATH，并将项目根目录和 Python 依赖路径加入 PYTHONPATH。仅读取 Git 对象和冻结脚本，运行隔离包里的本地测试平台。

```bash
PROJECT=$(pwd)
PIN="$PROJECT/docs/v1.10/pin_d.txt"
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
python3 -m tools.v110.history_d repos data history_d_checks.json
mapfile -t ids < <(python3 -c 'import json; print(*json.load(open("data/ids.json")), sep="\n")')
python3 -m tools.v16.precheck data "${ids[@]}" > v16_precheck.log 2>&1
python3 -m tools.v110.history_d repos data history_d_compatibility.json \
  --preflight-only --timer-compatibility
```

前两条 Python 命令应为定时器返回非零状态，同时保留完整提名和其他项目结果。最后一条命令验证定时器的补充检查。开发过程另用九项离线测试验证冻结锁定、Git 字节校验、平台摘要及失败记录。
