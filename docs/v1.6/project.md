# 公开工程清单导入

入口 `python -B -m tools.v16.project` 只做静态展开，不执行 filelist 命令、项目脚本、仿真或模型。要求 Python 3.12、pyslang 12.2 和允许非特权用户命名空间的 bubblewrap。隔离不可用时直接失败，不退回宿主机编译。

## 原生清单

操作者显式授权公开源根目录及相对该目录的文件。配置放在公开源根目录外。例如下列配置对应一个包含嵌套清单、头文件与两个 RTL 源文件的设计。

```json
{
  "top": "top",
  "rtl_files": ["rtl/leaf.sv", "rtl/top.sv"],
  "headers": ["include/width.svh"],
  "filelists": ["lists/start.f", "lists/sub/nested.f", "root.f"],
  "argv": ["-F", "lists/start.f"],
  "parameters": {"W": "12"},
  "timescale": "1ns/1ps"
}
```

依次在 `lists/start.f` 中填写 `-F sub/nested.f`、`-f ../root.f`、`+define+ENABLED+SHIFT=1`。在 `lists/sub/nested.f` 中填写 `+incdir+../../include`、`../../rtl/leaf.sv`。在 `root.f` 中填写 `rtl/top.sv`。每项可单独占一行。

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
python -B -m tools.v16.project "$PUBLIC_ROOT" --config "$CONFIG" > "$RUN/project.json"
python -B -m tools.v16.project "$PUBLIC_ROOT" --config "$CONFIG" --verify "$RUN/project.json"
python -B -m pytest -q tests/test_v16_project.py
```

- `-F` 引用清单的内容按该清单所在目录解析，`-f` 引用清单的内容按公开根目录解析。只接受显式列出的输入。支持 `+define+`、`+incdir+`、顶层 `-P` 和 `-pvalue` 参数、时标。禁止外部库、通配符展开、环境变量替换、脚本、命令替换和未支持的选项。仅接受简单相对路径、标识符及受限参数值。仅支持显式字面量 include，未激活条件中的引用同样校验。
- 宿主端用目录描述符逐层打开白名单条目，拒绝越界路径、符号链接、硬链接和非普通文件。未列出的同目录文件不会挂载。每次最多 20,000 项、256 MiB、32 层清单。解析器复用 `runtime.hardware.compile_manifest.CompileManifest` 与 `runtime.hardware.rtl_ast.compile_rtl`，只向隔离进程挂载只读公开快照、必要适配器和解释器环境。
- `seal` 绑定规范配置与原始输入 SHA-256，包括清单、头文件。展开前后重新核验源文件。回执还含精确编译选项、诊断码计数、实例路径、模块来源、实际参数、端口位宽和 generate 层次。保存回执后用 `--verify` 重算并逐项比较。
- `--packet` 适配仓库既有的可信公开 case.json 源索引，默认仅展开 DUT。附加 `--with-bench` 后按既有 `tools.v14r5.brief.bind` 约定使用顶层 tb 以及默认 1ns/1ps 时标。该模式只提取公开索引中的源码清单、头文件及顶层名，不向展开器传入输出标签。对来源不明的文件清单应改用独立审核的 `--config` 白名单。

## 已执行的验收

[六份公开摘录回执](project_replay.json)含 12 组展开结果，DUT 默认参数和带公开测试台的实际例化各 6/6 成功。前者累计 27 个实例、52 条非错误诊断，后者 33 个实例、97 条非错误诊断。预检曾省略默认时标，第 5 份公开测试台因源文件与测试台时标不一致触发 `MissingTimeScale`，已将这一结果单列保留。没有修改输入或诊断器。

复核时令 `PACKETS` 指向含数字编号子目录的归档，脚本只打开各组 `public` 下的公开文件。默认配置、带测试台配置和省略时标的预检都会重做。

```bash
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" python -B docs/v1.6/project_verify.py "$PACKETS"
```

这些是已选公开项目的裁剪输入，不代表完整上游工程都已接入。12 次展开不能增加真实故障、原生测试或 Agent 会话的计数。独立微例验证了 filelist、宏、include、参数和层次功能。
