# 使用与重放

本轮为 V1.6 收口提交 `0349e72` 上的研究补丁。需要 Python 3.12、pyslang 12.2、仓库测试依赖、Icarus Verilog 12 和可用的 bubblewrap 用户/网络命名空间。下列复核命令在版本库根目录执行，均不启动真实模型。只处理来源可信的公开 RTL 和测试台。

## 在一个项目上使用

`PUBLIC` 是只含 `case.json`、`bench.sv` 和清单中公开源文件的扁平目录，`SPEC` 是公开规格。输入遵循 [V1.5 观测格式](../v1.5/REPRODUCE.md)。先用一份原始仿真获得带物理行号的证据、首错和检查点表。此模式沿用 V1.5 正文，只在有重复失配且空间足够时补充观测，不把探针预测直接写作根因。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B aicflow repair-assist --packet "$PUBLIC" --spec "$SPEC" --out "$RUN/context"
```

以下是单独的离线搜索。它会另做一次原始仿真和至多 24 个单点变体的隔离测试，不能直接用于限两次仿真的会话。实测对某些单点算术、极性、比较边界有效，多行协议问题应留给代码助手。原目录不会被写入。

```bash
python -B aicflow repair-assist --packet "$PUBLIC" --spec "$SPEC" --out "$RUN/search" --search
cat "$RUN/search/selection.json"
```

只有已尝试候选中恰好一个公开通过时，才写出 `proposal.json`。它仍是假设。`AMBIGUOUS` 和 `UNKNOWN` 不自动交付补丁。使用 `search.json` 查阅每种改动的公开结果。供求解者阅读的范围仅为公开资料，不要提供下面的评价目录。

## 验收任意提交

由受信评价端单独执行。设 `ANSWER` 为已经固定的答卷，例如上述唯一提案，或使用 [原通用答卷格式](../v1.6/trial/answer-schema.json) 的模型输出。为每项编辑填写清单内文件名、从 1 开始的原始行号和该行去掉首尾空白后的完整文本。多项编辑都针对同一份原始文件。空白定位点仅限确实为空白的原始行。修改只写入一次性副本。

每个 `--extra` 目录只使用 `case.json` 和 `bench.sv`。追加测试可改变参数、位宽、激励。每套先跑原设计确定各自的观测位宽，再跑同一份候选，核对位宽、条数、全部期望输出和摘要。重复的测试台字节会被拒绝，内容不同仍需由评价者核查独立性。

```bash
python -B aicflow check-repair --packet "$PUBLIC" --answer "$ANSWER" \
  --extra "$ADDITIONAL" --extra "$STRESS" --out "$RUN/check.json"
```

省略追加测试时最多得到 `PUBLIC_ONLY`。`VERIFIED` 仅表示提供的全部检查都通过，不能代替形式等价、综合和时序验证。某一套检查不符将返回非零，绑定错误、仿真异常或无法验证时不得采用。使用 1 套公开、2 套追加时共需 6 次本地仿真。该入口不接受凭据、不调用模型、不自动覆盖工程。

## 复核研究结果

```bash
sha256sum --quiet -c docs/v1.6.1/SHA256SUMS
python -B -m tools.v161.audit stress
python -B -m tools.v161.audit external
python -B -m tools.v161.audit history
python -B -m pytest -q tests
```

[冻结清单](freeze.sha256)对应求解前的提交 `8d33319`。之后仅为顶层 `aicflow` 增加独立的 check-repair 分派，求解模块、策略和权重均不变。当前版本整包以 SHA256SUMS 为准，带 Git 历史时可通过 `git diff 8d33319 -- aicflow` 查看分派差异。公开复算检查数值、命名配对、候选顺序和通过条件，无法单凭脱敏汇总证明进程隔离或原始事件真实。

生成输入见 [新开源题](fresh.md)、[合成集](stress.md)、[旧公开工程](history.md)。对每个数据目录，协调端将公开题单独复制到不含参考解的目录，结构为每题的编号目录下仅含 public 子目录。合成组和旧工程另放原 ids.json。所有生成器、评价答案及保留激励均由评价端独占。下例中 OPEN、TEST 分别为公开副本和完整评价目录。运行原组实验用提供的冻结摘要，重建环境若产生不同的决策摘要应先调查差异。不要拿新摘要替换正式值。

```bash
# 五题开源组
python -B -m tools.v161.evaluate select "$OPEN" "$RUN/decisions" --jobs 4
python -B -m tools.v161.evaluate verify "$TEST" "$RUN/decisions" --jobs 4 \
  --seal 10f78da946577a3f1cd101aea7248a8b5c12be3cb6e52854958a0f8c2eceb38c > "$RUN/external.json"
diff -u docs/v1.6.1/external.json "$RUN/external.json"
# 合成组。改用对应的 OPEN 和 TEST
python -B -m tools.v161.evaluate select "$OPEN" "$RUN/synthetic" --stress --jobs 4
python -B -m tools.v161.evaluate verify "$TEST" "$RUN/synthetic" --stress --jobs 4 \
  --seal f20a8d3746c36456b6c1a2c3a5d59afa943f5d4e7d855a08a7daa400e32891bb > "$RUN/stress.json"
diff -u docs/v1.6.1/stress.json "$RUN/stress.json"
python -B -m tools.v161.challenge "$TEST" "$RUN/synthetic" "$RUN/stress.json" --jobs 4 | diff -u docs/v1.6.1/challenge.json -
# 旧工程。PUBLIC_DATA 和 VERIFY_DATA 由 history.py 生成
python -B -c 'from tools.v161.evaluate import Path,select,read; import sys; p=Path(sys.argv[1]); select(p,read(p/"ids.json"),Path(sys.argv[2]),4)' "$PUBLIC_DATA" "$RUN/historical"
python -B -m tools.v161.evaluate verify "$VERIFY_DATA" "$RUN/historical" --jobs 4 \
  --seal 52aac025b32669b61a75b6d61f7e342f074a7dbb457348cd4cbd2fe8bcecefc9 > "$RUN/history.json"
diff -u docs/v1.6.1/history.json "$RUN/history.json"
```

候选的公开测试结果有环境依赖，例如编译错误和超时的记录。重放应保留原始失败，不追加候选。实际的三组对照各共享重复候选的一次仿真，单一策略的候选上限不因共享而扩大。

### 事后检查上游修复能否由候选生成器原样表达

仅在冻结全部选择后由评价端执行。令 FRESH_PUBLIC 指向五题的公开副本。工具只取预检记录中的源码树摘要，在内存中逐一应用原候选词表并比对。它会拒绝原始树、已选编辑或已测量源码摘要发生漂移的输入。不会访问上游修复文件、补测候选、改动排序或把结果回传给求解器。无逐字节匹配仍可能存在行为等效的修复。

```bash
python -B -m tools.v161.reach external "$FRESH_PUBLIC" "$RUN/decisions" | diff -u docs/v1.6.1/external-reach.json -
python -B -m tools.v161.reach history "$PUBLIC_DATA" "$RUN/historical" | diff -u docs/v1.6.1/history-reach.json -
```

反馈 ZIP 是基于 `0349e72` 的增量包。可在该版本干净副本根目录覆盖解压包内的 AICFlow_V161 目录内容，再核对 SHA256SUMS。封存的 V1.6 原始会话、第三方 RTL、参考实现及私有绝对路径均不随包分发。

## 真实三组对照的只读复核

三题九次授权已全部使用。以下命令不会调用真实模型。公开复核验证封签内的预检、逐次预算、判分、成对统计和 CSV 一致性。原始凭据、提示、答卷、会话标识和事件流不随反馈包分发。

```bash
python -B -m tools.v161.score --public docs/v1.6.1/trial
```

令 LIVE 为受限原始归档中的 run 目录。以下检查器会核对事件摘要、模型返回、同一份输入和补丁、工具计数、时序及各配置上的检查结果。最后一条会执行本地 Icarus 仿真，验证补丁在第三套刺激下的行为。若需要单独从上游重建刺激并预检，可运行 `python -B -m tools.v161.robust "$REPOS" "$RUN/robust"`。真实会话执行器与这些离线命令分离，本批授权已经结束。

```bash
python -B -m tools.v161.score --trial "$LIVE/trial" --out "$RUN/verified"
for f in "$RUN"/verified/*; do cmp "$f" "docs/v1.6.1/trial/$(basename "$f")"; done
python -B -m tools.v161.timing "$LIVE/trial" | diff -u docs/v1.6.1/trial/timing.json -
python -B -m tools.v161.holdcheck "$LIVE/trial" "$LIVE/robust" \
  7056f2fbcdfc8362c71a8ccb66fddf2addf2921d45ecb0924043b1b0f5d4b395 | diff -u docs/v1.6.1/trial/holdcheck.json -
```

原始对照归档中 224 个文件的摘要清单 SHA-256 为 `aafbb4172e6f9de0d7723f9f35a8af2347653c4b8047a528bd67c858e0c407d4`。该清单与离线实验的 795 个文件分开保存。
