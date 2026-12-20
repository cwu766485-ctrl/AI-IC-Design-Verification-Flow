# R2 离线复核和单例使用

报告对应本地分支 `aicflow-v1.4-r2-portable-evidence`。在该分支的工作树根目录运行。反馈包仅含脱敏回执，不含任何上游 RTL、波形、原始真值或本机路径。解压后可直接用 `sha256sum -c SHA256SUMS` 检查文件完整性。

## 环境

使用 Python 3.12、pyslang 12.2.0、pyvcd 0.5.2、Icarus 与 vvp 12.0、Linux bubblewrap，另需仓库测试依赖。本轮工具版本和哈希见 frozen.json。需要已允许无网络用户命名空间的主机。开源部分从本地只读 Git 缓存读取，环境变量 FLOONOC_ROOT 指向 origin 为 `https://github.com/pulp-platform/FlooNoC.git` 且含固定对象 `8a67b860490b3b6b82289c281f5324b287572c8a` 的仓库。没有缓存时不要调换版本或将缺失记作通过。

## 从一个小例开始

以下命令在新目录里运行。witness 只读取公开观察，assist 是未通过推广门槛的实验入口。两者都只写本地文件，不调用模型，不能把 NATIVE 当成已经运行了原生工具。

```bash
set -euo pipefail
umask 077
WORK="$(mktemp -d)"
python -B -m tools.v14r2.panel smoke --out "$WORK/smoke"
PACKET="$(find "$WORK/smoke/public" -mindepth 1 -maxdepth 1 -type d | sort | head -n 1)"
python -B -m tools.v14r2.run witness --input "$PACKET" --out "$WORK/facts"
python -B -m tools.v14r2.run assist --input "$PACKET" --out "$WORK/experimental"
```

单例目录必须只含 unit.sv、case.json 及可选的 trace.vcd。witness 要求有效波形。使用自包含 RTL 和受信任的本地数据，不传软链接、硬链接、补丁、期望实现或故障标签。witness 输出 observations.json，包含所选场景、实际值和 VCD 证据。assist 输出 advice.json 与 seal.json，前者包含的源码只应保留在本地。单例进程会对单个公开输入运行所有四种方法，开销不可忽略。

case.json 的最小结构如下。示例时刻仅作格式说明，真实输入需与 VCD 和独立检查器对齐。

```json
{
  "top": "example",
  "scope": "tb.dut",
  "observe": "value",
  "scenarios": [
    {"samples":[15,25,35],"failed":false,"mismatch_bits":[]},
    {"samples":[55,65,75],"failed":true,"mismatch_bits":[0]}
  ]
}
```

每个窗口由调用方独立复位，按 VCD 原始 tick 严格递增。末端在该时刻变化发生前读取。时序样本须列出窗口内的每个上升沿，组合样本取稳定值。mismatch_bits 可整个省略，提供时必须是外部检查器计算的差异位，最低有效位编号为 0。两条示例不足以激活实验排序。信号宽度、作用域、复位语义与时刻需由调用方保证。工具不会从检查器状态反推正确的内部值。单文件、单端口和完整小波形是本轮边界。

## 整批复现

先完成环境准备，再在全新目录运行。已见样本的复跑仅供工程复现。不能把它当作独立新验证。

```bash
set -euo pipefail
umask 077
WORK="$(mktemp -d)"
python -B -m pytest -q tests --junitxml="$WORK/tests.xml"
(cd docs/v1.4/r1 && sha256sum --quiet -c SHA256SUMS)
python -B -m tools.v14r2.run experiment --out "$WORK/run"
python -B -m tools.v14r2.run report --input "$WORK/run" --out "$WORK/check"
diff -rq "$WORK/run/stats" "$WORK/check"
python -B -m tools.v14r2.recheck --input "$WORK/run" --out "$WORK/independent.json"
cmp "$WORK/independent.json" docs/v1.4/r2/independent.json
```

experiment 先登记程序和工具，再生成两组数据，在断网命名空间分别正序与逆序预测，检查逐字节一致性，最后在评价侧连接真值。report 只复核既有冻结输入、预测回执、仿真结果和评分。对同一批封签数据重复导出应完全一致。不同批次的机器版本、二进制摘要和实测时间可不同，不能抹掉差异后伪称完全一致。全部无有效输入时研究失败并停止，不产生成功结论。

recheck 为独立核验程序，只适用于本批全部样本有效且未截断的情况，假设不成立时中止。事后增加的观测记录核查可单独运行。

```bash
python -B - "$WORK/run" <<'PY'
from pathlib import Path
import sys
from tools.v14r2.witness import audit
for cohort in ('panel','public_ip'):
    print(cohort, audit(Path(sys.argv[1])/cohort/'public'))
PY
```

## 文件索引

- REPORT_CN.md 汇总发现与下一轮建议。protocol.json 为预登记规则，frozen.json 记录预登记文件及工具摘要。评估脚本、测试和事后观测工具另见 tests.json。
- results.json 包含队列、模块、命名、资源与门槛结果。independent.json 来自另一套复算程序。witness.json 只记录事后工程核验。comparison.json 仅包含合成成本压力测试，真实对照保持 NOT_RUN。
- cases.csv 每份输入四行。pair 是队列内匿名序号。rank 为命中区间的最小同分组末位，0 表示未入池或无可用结果。first、two 表示完整证据包里是否有精确引用覆盖目标行。
- routes.csv 每份输入一行。routed 为 1 表示输出精简提示。hit 为 1 表示提示包含故障行。lead_bit_hits 和 lead_contrast 是首个候选的位重合计数和正向激活差。缺少输出时留空。
- changes.csv 按结构、命名和相邻方法对比分解严格前五、前两包的得失。例如 CH 表示从 C 到 H。tests.json 记录全量测试、独立复算与代码摘要。

## 算法和限制

所有方法共享展开后的写入、guard 与端口索引。S 按不确定性、路径长度与角色分组。F 先比较失败窗口激活次数。C 再前置比较 `max(0, f·P − (p + u)·F)`，其中大小写 F、P 为失败和通过样本数，小写 f、p 为两组确定激活次数，u 为通过组未知次数。H 最先比较直接写入非全宽固定区间与失败位相交的激活次数。所有这些量仅用于同一输入内的排序。缺波形、对照不足或时钟不可信时回退静态排序。没有失败时不生成定位结果。

计入候选和源码行上限后，明确拒收放不下的整组。完整包的字节上限为 12,000 和 16,000，精简提示上限为 4,096。精简提示仅含符合条件的首个完整同分组。单一最佳结构路径可能忽略其他实例，同步和异步复位检查能力有限。缺失的执行路径也可能恰好对应缺陷。源码重叠、守卫可能激活、输入位差都不能直接证明因果关系。
