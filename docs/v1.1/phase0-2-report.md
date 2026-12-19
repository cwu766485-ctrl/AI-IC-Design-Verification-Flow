# AICFlow V1.1 Phase 0–2

开发分支 `aicflow-v1.1-hardware-aware-rtl-debug` 从正式标签
`v1.0.0`（commit `cb47841`）建立。阶段目标为 Baseline & Profiling、
Deterministic Evidence Extraction、RTL AST & Signal Dependency Graph。
使用原 V1.0 六个封签任务及 78 次已完成会话，未启动新增模型实验或仿真。

## Phase 0 — Baseline & Profiling

V1.0 原始回归 177/177 通过。新增三个针对性合同测试后，完整回归
180/180 通过（Python 3.12.13、pyslang 12.2.0）。

`runtime.profiling.Profile` 记录可观测工具调用 ID、完成状态、输出字符及 UTF-8
字节、字面文件读取区间、重复与首次读取字节、工具输出 Token 本地估计。
`agent_launcher` 将其写入可信侧 `profile.json`，并把文件 SHA-256
绑定到既有 `experiment.json`。模型报告的输入、缓存输入、输出 Token
以及 EDA、Agent 耗时仍由原有 Telemetry 与 receipt 提供。

历史重分析使用原 JSONL，校验事件 SHA-256、真实 usage、会话身份、
工具调用计数和所引用的封签输入文件。所有失败及超预算会话保留。

| 指标 | 实际结果 |
|---|---:|
| 会话总数 | 78 |
| PASS / BLOCKED | 56 / 22 |
| Token 超预算 | 19 |
| 模型报告输入 Token | 50,353,789 |
| 模型报告缓存输入 Token | 46,541,699 |
| 模型报告输出 Token | 364,898 |
| 工具输出字符数 | 33,150,653 |
| 工具输出 UTF-8 字节数 | 33,151,959 |
| 工具输出估计 Token | 8,288,316 |
| 字面首次读取字节（按文件与行去重） | 5,133,555 |
| 字面重复读取字节 | 24,010 |
| 首次读取估计 Token | 1,283,404 |
| EDA 累计秒数 | 2,728.158 |
| Agent 累计墙钟秒数 | 12,484.487 |

本地 Token 估计使用 UTF-8 字节数除以 4 向上取整。历史 JSONL
支持统计可见工具输出、provider usage 和 turn 数。任意 Python 程序、复杂
shell 管道、网络工具内部读取和模型底层请求次数无法从历史日志完整还原，
相应读区间仅统计成功的可识别公开输入命令，底层模型调用数为 UNKNOWN。

离线重放入口（输出路径应为新的可信侧文件）：

```bash
python -m runtime.profiling <normalized-results.json> \
  --roots-parent <private-campaign-parent> --output <private-profile.json>
```

## Phase 1 — Deterministic Evidence Extraction

`runtime/evidence` 将 UVM/VCS 日志转换为带 Event ID、源文件、行号、
时间、严重级别、事件分类、预期/实际值和显式信号注释的记录。
时间单位仅采用日志标注或调用者提供的 UVM 单位；时钟域和周期仅来自
明确边沿映射。错误、告警和事务按来源及标签聚合，保留首次和末次 ID、
出现次数、失败 ID 及相邻事件。证据库绑定原始日志 SHA-256 与原文行范围，
模型侧可以只使用紧凑摘要并请求 ID 对应的原文。

原文定位复用 V1 diagnosis 的 path/start_line/end_line/excerpt 结构。
模型返回 `{"evidence_id":"EVT_000001"}` 或已登记的 SRC ID 后，
`--materialize` 从封签源文件生成精确引用并执行 V1 校验。
现阶段以离线证据模块和 CLI 验证此过程。

```bash
python -m runtime.evidence.log_compactor <public-packet> \
  --uvm-time-unit ps --index <private-index.json> --output <compact.json>
python -m runtime.evidence.log_compactor <public-packet> \
  --index <private-index.json> --resolve EVT_000001
python -m runtime.evidence.log_compactor <public-packet> \
  --index <private-index.json> --source-span source/rtl/example.sv 10 20 \
  --output <extended-index.json>
python -m runtime.evidence.log_compactor <public-packet> \
  --index <extended-index.json> --materialize <diagnosis-with-ids.json> \
  --output <resolved-diagnosis.json>
```

Task02 正文压缩率按 UTF-8 字节计算，完整证据索引与原日志保存在可信侧。
验收脚本逐行匹配 V1 登记的 failure_signature；Task01/03 的 UVM
结尾 ID 计数也包含在召回分母内。所有事件 ID 均通过原文、起止行与哈希验证。
短日志含固定结构化元数据，因此摘要有可能比原日志长。

## Phase 2 — RTL AST & Signal Dependency Graph

固定依赖 `pyslang==12.2.0`，安装到独立环境：

```bash
python -m pip install -r requirements-hardware.txt -r requirements-test.txt
python -m pytest -q tests
```

`runtime/hardware/compile_manifest.py` 解析原 VCS 编译命令、嵌套
filelist、source order、真实 RTL 顶层、defines、include 路径、timescale
及顶层参数。记录源文件 SHA-256 和 elaboration diagnostics。六项 DUT
的 RTL 子集按原公开 testbench 参数进行 elaboration，其中 NMAForge
启用 CNM 和 Matrix B Cache，DSM FIFO 设 DATA_W=16、ADDR_W=3。
UVM 测试平台、加密 IP、外部库及层次参数覆盖需独立适配。

图包含层次实例、generate、参数、端口、信号、赋值、过程块、分支、
寄存器、存储器以及 case 驱动的 FSM 候选。边有 DATA、CONTROL、
SEQUENTIAL、PORT、RESET、ENABLE、MEMORY、UNKNOWN。位选与部分选择
保存在边上，支持固定范围查询，动态索引以保守的整信号范围参与追踪。
时序边保存触发时钟和条件保持信息。RESET/ENABLE 为条件及信号名称
推断，函数/任务影响和无法解析的引用保留 UNKNOWN。静态图属于
过近似，真实时钟周期、实际生效路径与跨周期切片由后续阶段实现。

编译配置 JSON 示例（字段按实际 RTL 源和原 VCS 命令填写）：

```json
{
  "argv": ["vcs", "-timescale=1ns/1ps", "-f", "rtl.f"],
  "top": "top",
  "rtl_files": ["rtl/top.sv", "rtl/child.sv"],
  "parameters": {"WIDTH": "16"}
}
```

```bash
python -m runtime.hardware build <rtl-root> <compile-config.json> --output <graph.json>
python -m runtime.hardware ancestors <graph.json> 'top.child.data_q[7:0]' --depth 3
```

图和 AST 保持在本地可信环境，可按需查询。现有独立 evaluator 与冻结补丁流程继续适用。

## 六任务离线验收

```bash
python -m runtime.v11_validation <private-task-catalog.json> --output <new-private-directory>
```

验收入口校验公开 packet 的全部输入哈希，使用原 VCS 编译命令和公开
testbench 参数，生成可追溯的证据索引、紧凑日志、静态图和统计收据。
私有目录、原始日志、源文件、graph、模型会话和答案不进入仓库。


实际结果（2026-12-19，pyslang 12.2.0）：

| 任务 | RTL 文件 | elaboration 错误 | 诊断总数 | 图节点 | 图边 | 日志原字节 | 摘要字节 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Task01 | 28 | 0 | 292 | 4,126 | 56,158 | 82,734 | 69,537 |
| Task02 | 28 | 0 | 292 | 4,127 | 56,144 | 1,398,854 | 7,908 |
| Task03 | 28 | 0 | 292 | 4,126 | 56,161 | 43,928 | 12,980 |
| Task04 | 3 | 0 | 36 | 113 | 934 | 717 | 882 |
| Task05 | 1 | 0 | 2 | 42 | 106 | 734 | 927 |
| Task06 | 21 | 0 | 62 | 2,680 | 43,033 | 22,063 | 1,910 |

| 验收指标 | 目标 | 实际 |
|---|---:|---:|
| V1.0 原测试回归 | 177/177 | 177/177 |
| 历史会话离线重分析 | 78/78 | 78/78 |
| Task02 日志正文压缩率 | ≥95% | 99.43% |
| 已登记关键故障签名召回 | 100% | 27/27 |
| 证据原文定位准确率 | 100% | 7,020/7,020 |
| V1 citation 格式校验失败 | 0 | 0（98 条故障引用） |
| 实际 DUT 配置解析 | 6/6 | 6/6 |
| 跨模块、参数化、generate、位选和条件依赖 | 支持 | 合成微型 RTL 合同测试通过 |

诊断总数保留 warning。六任务结果属于真实 RTL 静态解析。端口连线、数据与
控制边为保守静态关系，条件保持表示可能保持，函数副作用需进一步分析。
证据引用结果来自离线确定性转换，尚无新增真实模型会话使用这些模块。
