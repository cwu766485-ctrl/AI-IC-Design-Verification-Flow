# AICFlow V1.0 架构

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

## Phase 0–2 执行架构

```mermaid
flowchart TD
    C[私有评价器 M4.1] --> H[校验封签与 A/B handoff]
    H --> A[全新独立 Codex Session]
    H --> B[全新独立 Codex Session + AICFlow]
    A --> P[权限配置 Shell]
    B --> P2[权限配置 Shell + 原 Stage Runtime 与 Evidence Collector]
    P --> V[受控 VCS 原种子请求]
    P2 --> V
    V --> L[固定 RTL 快照编译与仿真]
    L --> E[原始日志与独立模型诊断]
    E --> F[冻结诊断及可选补丁]
    F --> S[私有评分]
    F --> G[既有 M4 候选验证门禁]
    S --> R[匹配实验记录]
    G --> R
```

图中的 A/B 各运行独立的进程、目录、临时 Codex HOME、请求目录和
评价日志；两组的输入数据和仿真命令相同。VCS 网关实例也是每个会话
分别独立创建的。受控工具入口允许对固定输入执行真实 VCS 复现。
评价器不采用模型提供的任意命令、文件路径或修改后的 RTL 进行
Phase 2 的 VCS 请求。可选候选补丁冻结后由评价器审查和验证。

## 增量模块

| 文件 | 责任 |
|---|---|
| runtime/agent_launcher.py | 新建实验目录、复用 M4 handoff/freeze、模型进程生命周期、预算和 VCS 请求协调、保存返回工件 |
| runtime/model_adapter.py | 检测已安装 Codex CLI、验证 ChatGPT 登录、构造全新 exec 命令 |
| runtime/isolation.py | 临时认证目录、环境变量白名单、命名文件系统权限、网络禁用和主动探针 |
| runtime/telemetry.py | JSONL thread/item/turn 事件、工具和 Token 计数、预算异常 |
| runtime/diagnosis.py | 结构化诊断扩展、原始证据引用及时间/周期校验 |
| independent_blind_debug.py | 兼容原冻结与评分合同，可选补丁及仅诊断阶段比较 |

既有 Stage Runtime 负责 EDA 阶段级的执行合同、状态分类和日志。
DAG Engine 保留拓扑调度、checkpoint、缓存和 resume 能力。
独立 Agent 运行层负责模型会话和实验控制，继承现有 EDA 脚本，无需
创建第二套 RTL 验证系统。

## 后续 Phase 的准入

Phase 3 使用冻结输出进入已有 RTL-only patch apply、静态完整性、编译和
回归流程。Phase 4 使用原种子、定向、独立隐藏随机、mandatory，
并由评价器完成 Assertion 和 Semantic Correctness 审查。
Phase 5 以六个现有真实/变异分层样本为起点，扩展样本数必须逐项
取得可复现来源。Phase 6 使用相同模型、预算及评估规则的独立重复试验。
Phase 7 按发布验收矩阵判定版本 Tag。尚未满足的门槛在发布报告标记。
本轮未开发 Multi-Agent、新 Formal、PPA Optimization 或 RTL-to-GDS。
