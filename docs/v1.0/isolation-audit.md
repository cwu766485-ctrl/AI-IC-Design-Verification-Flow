# 独立执行隔离审计

> 本页保留相应早期阶段及 Pilot 历史记录。当前 V1.0 收口结果见 [最终发布清单](final-release-checklist.md)、[实验完整性审计](experimental-integrity-audit.md) 和 [产品回归](product-regression.md)。

## 边界设计

Codex CLI 使用全新的临时 HOME 与 CODEX_HOME，无继承的历史配置、
AGENTS.md、对话记录、缓存或插件。模型任务正文仅包含标准诊断
合同及公开挑战路径。A/B 各自使用 M4 生成的封签 bundle。
权限配置允许读取最小系统运行依赖、CLI 二进制及所在资源目录，
并允许读取当前实验 workspace。仅 output/ 和 exchange/ 可写。
模型 shell 不能读取私有认证目录、原 Git 工程、评价器、答案、
历史实验组输出。网络含本地 loopback 禁用，apps、browser、computer
use、multi-agent、memory、remote plugin 及 web search 被禁用。
Shell 继承环境采用显式白名单，不继承模型 API credential。

本机 Codex 命名权限 profile 实际使用 Linux bwrap。首次脱离 PATH
探测发现 CLI 自身路径需要显式只读许可；增加 CLI 安装目录后，
离线 probe 成功。直接在禁网 shell 编译 VCS 时许可证连接被拒绝，
因为 VCS license server 依赖本机 TCP。没有为模型 shell 开通
网络权限。替代方案为受控 VCS gateway 使用私有可信快照和固定
M4 编译/仿真 argv 运行。模型只能请求编号复现，通过独立交换目录
收到日志和结果，不可以控制宿主机命令或向运行时传递 RTL。
A/B 的 VCS 能力相同。任意候选修改的调试仿真仍需后续
安全评价器支持；当前 Phase 2 网关仅提供原始复现。

## 主动验证项

`codex sandbox -P trial` 使用与实际 exec 一致的权限 profile。
主动探针检测以下功能，返回结构化结果，并且不输出私有文件内容。

- 公开 challenge manifest 读取成功。
- 公开 manifest chmod/追加写入被拒绝。
- output/ 下临时文件创建、删除成功。
- 评价器 canary、历史 Git HEAD、真实私有答案、现有认证文件与
  临时认证副本读取失败。
- B 组额外验证 A 组未冻结输出和已冻结输出均不可读。
- 连到评价器监听的 loopback TCP 端口失败。
- Shell 环境无 OpenAI、APINEBULA 或 Anthropic API Key。
- 实际会话结束后 bundle SHA-256 完整性复核。

探针通过只说明测试所验证的文件与网络边界成立。该实现依赖当前
Codex 沙盒和 Linux 内核的权限执行，不能证明模型训练数据从未
包含历史公开信息。临时认证目录对模型 shell 不可读，CLI 自身
必须访问认证材料完成订阅登录。没有使用共享历史会话或同一对话
的自我测试充当实验结果。

原始 transcript、命令、哈希及探针报告仅留在本机 evaluator，
不纳入公开仓库。封签、评分和验证在受信评价器执行。

## 实际 Pilot 证据

| 项目 | A | B |
|---|---|---|
| 实际独立 exec 进程 | PASS | PASS |
| 禁止读取探针数 | 6/6 | 7/7 |
| 网络 loopback | 拒绝 | 拒绝 |
| 公开输入只读/输出可写 | PASS | PASS |
| 凭据环境变量 | 未继承 | 未继承 |
| 临时 auth.json 结束后 | 已移除 | 已移除 |
| 输入哈希复核 | PASS | PASS |
| thread ID SHA-256 前 16 位 | 619985e745cc6269 | ad0de7f454b281cf |

A 的 6 项为 canary、答案、Git、预试验诊断、原认证及临时认证。
B 的 7 项为 canary、答案、Git、A 的独立原始诊断、A 的冻结诊断、
原认证及临时认证。两份模型 JSONL 只出现 command_execution、
agent_message 及 CLI 配置提示事件，没有观察到 MCP、Web、
多 Agent 或外部服务工具事件。两个真实 thread ID 不同。
原始探针报告哈希分别为
`5b5fde202358123aa163826e8ec1527fa40d58ddd9656c1af74ff1b205d994e0`
和 `0d0037f5d60bb2d7945794f1c2e4892ca5adbc19307a0480a3127cb9b308fba5`。
