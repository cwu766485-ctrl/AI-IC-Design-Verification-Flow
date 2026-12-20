# 离线复现与回执索引

使用 aicflow-v1.4-cross-project-rtl-debug 分支中包含本报告的提交。只在独立工作树执行。基线提交、历史输入摘要和版本分别见 historical_replay.json、tests.json。反馈包只提供公开结果。运行代码从对应本地分支读取，旧试验目录由本地保管人提供。以下变量均为本机绝对路径，不能把真实目录写入对外反馈。

## 输入与前置条件

- BASE 为干净的 detached 29a04d4 工作树。首次准备时设置 BASE 为不存在的目录。已有符合条件的工作树可以直接用。
- KIT 为附件解压后的脚本目录，包含 SHA256SUMS、audit_v13.py、rank_train.py、rank_infer.py、demo_buffer.py 等。校验和文件本身的摘要在 tests.json。
- OLD 为 V1.3 closure 原始试验根目录，直接包含 dev 和 panel，二者都有 public、oracle、truth.json、forward、reverse、preflight.json 和 seal.json。R3 为与 dev 对应的旧 R3 试验根目录。不能使用 legacy、摘要压缩包或原六题替代。只有外层调度与评分端读取这些目录。正式预测仅挂载 public、可选的公开故障波形、权重和必要的程序文件。
- 使用独立 Python 3.12.13 环境，pyslang 12.2.0、pyvcd 0.5.2、pytest 9.2.0 及仓库测试依赖。将本地 Icarus 12.0 和 vvp 加入 PATH。需要允许 bwrap 创建独立网络命名空间。仓库、附件和试验目录均应位于 Python 安装目录和系统库目录之外。不得关闭断网要求来消除报错。
- V1.4 是源码仓库中的可选实验入口。下面的命令不会启动商业工具或被测 Agent。复跑已经公开的确认集只验证复现性，不能再次当作独立确认。

## 完整命令

在本地设置 BASE、KIT、OLD、R3 后，从 V1.4 工作树根执行。首次创建旧树时需要 Git 工作树元数据写权限。若缺少某个输入，保留错误，独立的 split、train 和 diagnose 可分别运行。旧输入缺失时不能给历史复现或整体通过结论。

```bash
set -euo pipefail
umask 077
export BASE KIT OLD R3
: "${BASE:?}" "${KIT:?}" "${OLD:?}" "${R3:?}"
PIN=29a04d4e5c2b1515a4172bbaceefdc26714b8f64
git merge-base --is-ancestor "$PIN" HEAD
if ! test -e "$BASE"; then git worktree add --detach "$BASE" "$PIN"; fi
test "$(git -C "$BASE" rev-parse HEAD)" = "$PIN"
git diff --exit-code "$PIN" -- runtime aicflow tools/v13 tools/v12 docs/v1.3 configs/v1.3
export OUT="$(mktemp -d)"
export PYTHONDONTWRITEBYTECODE=1
python -B -m tools.v14.run preflight --out "$OUT/preflight"
python -B -m tools.v14.run replay --out "$OUT/replay"
python -B -m tools.v14.run split --out "$OUT/splits"
python -B -m tools.v14.run train --out "$OUT/train"
python -B -m tools.v14.run admission --out "$OUT/admission"
python -B -m tools.v14.run confirm --out "$OUT/splits/confirm"
python -B -m tools.v14.run diagnose --out "$OUT/diagnose"
python -B -m pytest -q tests --junitxml="$OUT/v14.xml"
python -B -m tools.v14.run verify --out "$OUT/verify"
python -B -m tools.v14.run package --out "$OUT/AICFlow_V14_R1_Feedback.zip"
python -B -c 'from tools.v14.package import verify_zip; import sys; print(verify_zip(sys.argv[1]))' "$OUT/AICFlow_V14_R1_Feedback.zip"
```

原始实验在统一 CLI 整理完成前按同样函数分段执行。预检直接在 BASE 运行附件自测与基线回归。先生成开发数据和训练特征，再在隔离进程运行附件训练器。先跑 panel 和 validation，封签后生成 confirm。其余已见试验可以同期运行。统一入口顺序化这些步骤，目录拒绝覆盖。独立复核会读取完整原始回执。训练器在独立命名空间中实际运行的命令如下。

```bash
python -B /kit/rank_train.py /train.jsonl /result/fit
```

训练输入从注册模板、分区、故障与修复同刺激差分、公开包摘要和训练预测封签重建。仅选原名一份。训练目录不挂载到推理进程。两种顺序的确定性输出应相同。复现时首先比对 method.json 内的程序、确认集编号、权重摘要与 gates.json 内各套件的 predictions。计时、内存、测试 XML、运行日历和个别环境回执随机器变化。报告叙述对应归档批次，复跑以新批次表格为准。

## 数据字典

| 文件 | 用途 |
|---|---|
| protocol.json、corpus.json、perturb.json、contract.json | 预登记预算、分区、无关输出干预和诊断契约 |
| method.json、source_audit.json | 确认前冻结记录、语法与语义近重复、各分区差分与波形摘要 |
| historical_replay.json、tests.json、gates.json | 历史只读复评分、回归统计、逐套件封签与最终判定 |
| admission.csv、summary.csv | 逐输入各方案和分层汇总。pair 只在各 cohort 内配对，未提供目标行或原始 ID |
| lost24.csv | 原 panel 匿名漏项按最先阻塞阶段及干预结果分组。按 n 加权，标志可同时成立 |
| paired.csv | 同故障两种命名的两包变化、同漏、入池与支持组末位及交付联合一致性 |
| projects.csv、leave_one_out.csv | 族级统计与逐族剔除宏平均。omit 为 ALL 时包含所有族，单族不计算空补集 |
| cost.csv、ablation.csv | 按协议、命名、额度分账。仅可行交集作配对差，另列整体上下界 |
| model.json、trainer_raw.json、training_receipt.json | 附件权重、原训练回执及外层来源审计。保留研究模型，不自动部署 |
| diagnostic.csv、simulation.json、diagnostic_audit.json | 每协议每策略每版本的查询、首次正确定位、重放、成本和引用核验 |
| mechanism.json、perturbation.json | 自动与显式角色的逐项检查，以及负载变化的差分核验 |

A0 和 A1 按各自原池相对额度计算。A2 至 A5 为 64 条、96 行。keep 与 swap 分别表示绝对预算下保留原池与可替换，数字为候选上限，行数是其 1.5 倍。不可行时保留独立 P0 回退记录，计入意向分母，成功下界取 0，上界取 1。此类行的名次和条数 0 表示未执行该臂。min_pre_tie 为接纳前待选组的最小覆盖组大小，0 也可能表示已在保护集合中。min_equal_vector 是学习器输入特征完全相同的最小覆盖组，0 表示候选全集不覆盖。two 只计真实前两包引用，physical 为物理序位，top5 与 mrr 用支持组末位，无支持时按池尾。联合一致包括双方同漏，须结合 both_miss 查看。训练与验证仅作开发描述，不能和确认集合并。

在解压目录可执行 `sha256sum --quiet -c SHA256SUMS`。压缩包不包含原始源码、波形、标签映射、逐例私有日志、私有路径、密钥或历史补丁。私有试验根目录和原始附件在本机单独保存。
