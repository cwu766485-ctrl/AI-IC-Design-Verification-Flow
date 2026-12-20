# 使用与复核

## 对指定信号做只读排查

从仓库根运行。准备 Python 3.12 及 requirements-test.txt 中的依赖。使用可信、可公开给工具读取的 RTL 快照。在本地把示例目录、顶层、编译顺序和完整层次信号换成自己的实际配置。

```bash
python -m tools.v13.triage --root ./rtl --top core \
  --rtl datapath.sv --rtl core.sv --observe core.done --limit 20
```

该命令用 pyslang 做静态展开，不调用模型、仿真或修改设计。可重复指定 --observe，最多 24 个已解析信号。按同分组返回最多 200 个位置，查看 file、start、end、distance 和 uniform_peers。查看 omitted 和 traversal.truncated 判断是否缺项。遇到未解析的信号会报错，不能将 NO_HINTS 当作验证通过。该入口用于人工查看，不计入封签的 E5 分数。

只支持给定文件顺序的可展开 RTL，不自动猜测第三方 IP、宏、库和约束。跨端口位序或边界变化、RAM 写地址、多维选择和时钟跨域需人工确认。实际工程应以原项目的测试和独立回归为准。禁止依据结构差异直接修改测试、断言或黄金结果。

## 离线实验

预登记 3de1d6d，方法与生成器 fc21285，数据摘要 527a338，隔离和评价 c837529。使用独立 Python 3.12 环境、pyslang 12.2.0、pyvcd 0.5.2、Icarus 12.0、vvp 和 Linux bwrap。每次创建新目录。R3 指向既有合成主集及压力集的目录，包含 public、oracle、truth.json。若没有 R3，可先用 python -m tools.v13.challenge 在新目录重建。其他工具版本可能导致清单变化，遇到指纹不符时应保留失败。

```bash
set -eu
umask 077
D=$(mktemp -d)
mkdir "$D/dev"
cp -r "$R3/public" "$R3/truth.json" "$D/dev/"
python -m tools.v13.panel "$D/panel"
python -m tools.v13.isolate "$D/dev" 5
python -m tools.v13.isolate "$D/panel" 5
python -m tools.v13.close --dev "$D/dev" --old "$R3" --panel "$D/panel" --output "$D/results.json"
python -m tools.v13.funnel --dev "$D/dev" --old "$R3" --panel "$D/panel" --output "$D/funnel.csv"
python -m tools.v13.advantage
python -m pytest -q tests --junitxml="$D/suite.xml"
(cd docs/v1.3 && sha256sum --quiet -c SHA256SUMS)
```

原始 trial 只保存在私有目录。预检收据绑定完整公开清单、真值摘要、代码、协议和工具版本。预测沙箱挂载公开包和依赖白名单，不挂载生成器或真值。评价端检查正反序输出、标签配对、实际仿真和两包回执。preflight 随解释器环境变化，预测摘要不含耗时和峰值内存。结果中的 fresh 指已见 R3 开发集，panel 指本轮新结构。不得将重复复跑计作新盲测。
