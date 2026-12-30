# 使用与复核

在本地分支 `aicflow-v1.4-r3-counterfactual-debug` 的工作树根目录执行。以下操作只用于受信任的公开设计或自制样例。需要 Python 3.12、pyslang 12.2.0、pyvcd 0.5.2、仓库测试依赖、Icarus 12.0 与同前缀的 vvp、可建立离线命名空间的 Linux bubblewrap。工具版本与二进制摘要见 lock.json。程序不会安装依赖、启动真实 Agent 或向外发送数据。

## 先看失败，再验一次候选

以下示例从八个奇偶校验检查点中发现两个错误，之后验证已知正确的候选。保留 begin 返回的 seal。不要在提交候选时重新计算封签。示例中的正确件仅用来演示，真实任务应由使用者独立提出补丁。

```bash
set -euo pipefail
umask 077
W="$(mktemp -d)"
cp -r examples/v14r3/packet "$W/case"
python -B -m tools.v14r3.pair begin --input "$W/case" --session "$W/session" | tee "$W/start.json"
SEAL="$(python -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["seal"])' "$W/start.json")"
cp examples/v14r3/patches/correct.sv "$W/case/candidate.sv"
python -B -m tools.v14r3.pair finish --input "$W/case" --session "$W/session" --seal "$SEAL"
```

- 初始目录只放 unit.sv、bench.sv、case.json 三个普通文件，拒绝链接及其他文件。顶层 tb 应按顺序打印 `OBS 序号 二进制值`，序号从 0 连续递增，值宽度固定。未知值、漏项、附加打印、未通过编译或超时都不能视作成功。case.json 只接受顶层 top、输出名 observe 和非负整数数组 expected。检查端口、采样时机与预期真值必须由可信测试台提供。工具不会独立证明测试台是否正确接线。
- 只在 `REPRODUCED` 时继续。把单文件候选放入同一输入目录，名字为 candidate.sv，保留其他三个文件。完成时 `PUBLIC_PASS` 退出码为 0。尚有失败或出现退步时退出码为 1，输入、环境或执行错误返回 2。使用 regression.sv 在新目录重走示例会得到 `REGRESSION`，首个新增失败在序号 4。
- 一份目录只允许一次 finish。基准散列需由外部调用方保留，防止误改，不提供对恶意本地进程的认证。封签和原始观测只在私有目录保存。补丁必须另做独立验证。禁止让调用方改写检查器或把通过有限刺激说成设计等价。
- 对多文件设计、外部 include、UVM、VHDL、X/Z 语义或无法保证构建一致的项目，沿用原有验证流程。不要在未确定需要这些工具时预先付出它们的成本。

## 三个独立入口

下面各条是互相独立的示例。observe 和 review 连用会耗费三次仿真。两次上限下使用上面的 pair 即可。

```bash
umask 077
DEMO="$(mktemp -d)"
python -B aicflow diagnose observe --input examples/v14r3/packet --out "$DEMO/observe"
cp -r examples/v14r3/packet "$DEMO/review-input"
cp examples/v14r3/patches/regression.sv "$DEMO/review-input/candidate.sv"
python -B aicflow diagnose review --input "$DEMO/review-input" --out "$DEMO/review" || test "$?" = 1
python -B aicflow diagnose probe --input examples/v14r3/packet --out "$DEMO/probe"
```

probe 仅限离线研究。每个新输出目录包含 summary.json、result.json 与 receipt.json。对话只需摘要。详细记录可能含源码、编辑文本及路径，应留在本地。候选假设不会自动写入源码。收到 ABSTAIN 时可查看原因，无需将静态顺序首项当成答案。没有正确件、附加激励、真实模型或网络访问权限的推理子进程只收当前公开包。该隔离为实验防泄漏措施，禁止用来运行不可信上传。

## 复现整批

从仓库的 docs/v1.4/r3-open.md 与 r3-history.md 获取指定的四份开源文件和四份历史文件，分别设置 AICFLOW_R3_UPSTREAM 与 AICFLOW_R3_HISTORY。缓存与原始结果保存在代码树和工具链目录之外。合成设计说明见 r3-fresh.md。资料准备与离线运行分开。缺少缓存、工具或权限时中止，禁止减少分母。

```bash
set -euo pipefail
umask 077
R="$(mktemp -d)"
python -B -m tools.v14r3.study lock "$R/trial"
python -B -m tools.v14r3.study run "$R/trial" --jobs 4
python -B -m tools.v14r3.study verify "$R/trial"
python -B -m tools.v14r3.validation "$R/trial" "$R/validation"
python -B -m tools.v14r3.evaluate "$R/trial" "$R/validation" "$R/export"
python -B -m tools.v14r3.audit "$R/trial" "$R/audit.json"
python -B -m tools.v14r3.stress "$R/trial" "$R/stress"
python -B -m pytest -q tests --junitxml="$R/tests.xml"
(cd docs/v1.4/r3 && sha256sum -c SHA256SUMS)
```

lock 固定预测侧、数据生成器与运行环境。每次新批次用空目录。比对 lock.json 中的代码与工具摘要，再比较 receipts.json 中的 predictions.predictions 及 cases.csv 中除计时外的字段。不同主机二进制摘要、秒数和含计时的回执会变化，不能为匹配旧哈希而删除字段。validation 和 audit 是封存后的评估工具，只对仓库固定的受信任构造运行，不能传入来源不明的设计。评估端能够读到真值。签名文件与结果同机存放，属于可复核的内容摘要，没有独立时间戳或第三方见证。

cases.csv 的 pair 在所有组内统一编号，variant 区分原名和改名。S、X1 至 R32 均为命中目标行的最小同分组末位，0 表示未覆盖。joint 记录同一对全部名次和路由一致性，历史单例不适用，填 0。exact 表示发出建议且编辑行命中，confirmed 表示发出的建议通过附加激励。review 为事后提供正确件的正控制。stress.csv 为另行构造的审查对照，同一 pair 表示同一故障。每一行都是独立预算。
