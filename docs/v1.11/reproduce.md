# 复核与重建

## 快速复核

在仓库根目录或反馈包解压根目录用 Python 3.12 执行。复算只使用标准库，检查试验范围、预算、并列证明覆盖、血缘、选中树的额外仿真回执以及汇总表。脱敏台账可用于复算，逐次重新仿真还需要原始公开夹具及本机工具链。

```bash
python -B -m tools.v111.recount
```

完整回归在研究分支执行。环境为 Linux、Python 3.12、pyslang、pytest、Icarus Verilog 12.0 及允许隔离命名空间的 Bubblewrap。测试回执在 [tests.json](tests.json)，原始含主机名的 XML 仅归档到本地。初版在加固前的整库回归为 1790 项，最终为 1802 项，其中 57 项属于 V1.11。

```bash
python -B -m pytest -q tests
```

## 单题使用

仅向求解器提供 public 目录，目录包含平铺的 RTL、bench.sv 和 case.json。运行会将仿真回执和建议写到新的本地目录，不修改输入。若没有可靠候选，保留 UNKNOWN 或 AMBIGUOUS。文件 search.json 可能包含源码，禁止直接作为公开报告。

```bash
umask 077
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
scratch=$(mktemp -d)
cp tools/v111/fixtures/transfer/transfer.py "$scratch/"
python "$scratch/transfer.py" freeze
cmp "$scratch/freeze.json" tools/v111/fixtures/transfer/freeze.json
python -B -m tools.v111 --packet "$scratch/data/7bccea928c1a27c4/public" --cap 24 --out "$scratch/proposal"
```

该示例使用定向合成题，仅演示接口。selection.json 是公开选择，proposal.json 是待验证建议。CLI 默认 strict，兼容旧 RTL 时仅使用已通过预检的 profile。

## 重建实验材料

[版本表](versions.json)绑定每轮的代码与选择提交。原始算法对应 27c80c7，第二轮对应 a2532b0，定向配对对应 ee59590。在独立工作树中切换到相应代码，避免把后来的求解器与较早的清单混用。每个 worker 只读挂载求解所需源文件和单题 public，运行于无网络命名空间。源码清单位于 solver.json、solver-r2.json、solver-r3.json。确认决策内容和密封值一致后，才将选中的同一补丁应用于 private 与 stress。原始回执与诊断日志保存在本机受限目录，反馈包没有收录上游 RTL 或历史私有数据。

在完整研究仓库执行以下命令。参数 PUBLIC_GIT 表示本地公开 Git 仓库根目录，各仓库按 owner/repo 布局，需包含清单引用的提交和文件对象。两个历史构建器都检查首父关系和 Git 对象。复制构建器到新目录，避免覆盖记录。A 组先补齐同一版本的存储器依赖。B 组的两个旧预检元数据文件由最后一条命令产生，它们不在求解器的挂载范围内。

```bash
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
scratch=$(mktemp -d)
cp -R tools/v111/fixtures "$scratch/build"
python "$scratch/build/a/history_a.py" "$PUBLIC_GIT" "$scratch/a" --generate-only
python "$scratch/build/b/history_b.py" "$PUBLIC_GIT" "$scratch/b" "$scratch/pre.json" --generate-only
python -B -m tools.v16.precheck "$scratch/b" 724db6a734a4a303
python "$scratch/build/control/controls.py" generate --data "$scratch/control" --freeze "$scratch/controls.json"
mkdir "$scratch/r2" "$scratch/r3"
cp "$scratch/build/replication/replication.py" "$scratch/r2/"
cp "$scratch/build/transfer/transfer.py" "$scratch/r3/"
python "$scratch/r2/replication.py" generate
python "$scratch/r3/transfer.py" freeze
cmp "$scratch/r2/FROZEN.sha256" "$scratch/build/replication/FROZEN.sha256"
cmp "$scratch/r3/freeze.json" "$scratch/build/transfer/freeze.json"
```

最终配对脚本曾在首次仿真前更正一个用作标识符的 Verilog 保留字。历史定时器台架在采集前显式建立锁存初态，视频台架的水平周期为缩短配置。原始尝试的未知值、超时、依赖缺失和旧观察器不兼容日志均留在本机。每轮首次评分前已锁定最终数据。五批输入共 236 个文件重新构建后字节一致。

若有原始公开材料并希望全量复演，在独立、可丢弃的同版本副本中运行 `tools.v111.audit`、`tools.v111.evaluate preflight`、`select` 和 `verify`。各命令支持 `--help`，输出采用排他创建。审计需要历史开发集和先前的公开实验目录。旧结果文件不能覆盖，正式复核应将新文件与台账逐项比较。每轮评测程序均在对应版本的求解器清单上执行，版本混用会中止。不要把诊断性重放计入新样本。
