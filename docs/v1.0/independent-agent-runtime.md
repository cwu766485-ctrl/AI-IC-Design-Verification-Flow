# Phase 1 独立 Agent Runtime

## 本机后端与授权

PATH 中未直接发现 Codex CLI，但 VS Code Server 的 OpenAI 扩展内
存在 Codex CLI 0.173.0-alpha.4.1。实际执行
`codex exec --help` 和 `codex login status`，确认支持 JSONL、
临时会话、新建工作目录及当前 ChatGPT 登录。认证文件元数据
表明认证模式为 ChatGPT，API key 字段为空。未输出令牌值。

V1.0 只接受现有 ChatGPT 认证。使用临时 HOME、独立 CODEX_HOME、
内置 OpenAI provider、forced_login_method=chatgpt，未传入 API Key、
第三方 endpoint、历史插件、个人配置或历史会话目录。实际账户额度
及费用账单无法由本机实验接口精确获取，故费用标记 UNKNOWN。
没有购买服务或启用 API 计费后端。账单余量及是否触发额外
计费不从 Token 数推断。

参考 [OpenAI CLI 非交互执行](https://developers.openai.com/codex/cli)、
[OpenAI 权限配置](https://developers.openai.com/docs/config-file/config-reference)；
实现参数同时以本机 CLI help 和实际探针为准。

## 启动合同

运行入口为 `python -m runtime.agent_launcher`。
每个实验使用全新受信评价目录，复制 M4 已封签 packet 及对应 seal，
保留原私有配置文件的固定哈希。A/B workspace 与评价目录分离。
实际启动前明确模型、reasoning effort 和同一个预算 JSON。
CLI 生成独立 thread ID；launcher 不使用 resume/fork。
会话日志及诊断保存在本机私有目录，以哈希锚点供核查。

示例（占位路径，不包含真实认证或私有工件）：

```bash
python -m runtime.agent_launcher \
  --config /private/task-config.json --trial /private/new-trial \
  --workspace /isolated/arm-a --private /private/run-a \
  --arm A --model gpt-6.2-sol --effort medium \
  --budget /private/budget.json \
  --deny-probe /private/canary \
  --deny-probe /private/answer.json
```

重复时必须使用新的 trial/workspace/private 目录。
同一对照试验中 B 使用独立 workspace/private 和相同 trial。
模型认证来源默认使用当前账号已有的 auth.json，仅允许 ChatGPT
认证。临时认证副本权限 0600，运行结束删除；私有会话日志不上传。

## 预算及遥测

| 资源 | 控制方式 |
|---|---|
| 模型、reasoning | CLI 显式请求，两个 arm 使用同一参数 |
| 总 Token | CLI turn.completed 提供实际 input/output/cached input；回合结束核验，CLI 无硬 Token 预扣接口 |
| Tool calls | JSONL 可观测的 command/file/tool item ID 去重；流式发现越界后终止整个进程组 |
| Simulation count | 每个独立 VCS 网关限制请求次数；仅受信固定命令可启动实际仿真 |
| Wall-clock | 统一正数秒预算，超时停止进程组及限制原种子命令超时时间 |
| EDA runtime | 复用 M4 command 记录真实编译/仿真秒数；与模型墙钟时间分开 |
| 费用 | UNKNOWN，未调用任何付费 API 后端 |

Token 和工具事件的限制具有观测粒度，单次模型回合可能先消费再返回
用量，已启动的 shell 命令也可能先执行再发出事件。越界结果标记
BLOCKED 并完整保留，禁止纳入合格实验。当前不宣称能够对
Codex 提供商实现逐 Token 硬截止。工具计数是可观测 item 数，
不是提供商内部所有调用的计数。

## 完整性及异常

在模型执行前检查 M4 seal、输入哈希、权限及登录状态。
运行期间记录原始 events.jsonl、stderr、受控 VCS stage 日志，
结束检查输入目录、冻结诊断文件并记录 SHA-256。模型退出异常、
权限不满足、恶意或超限请求、时间/Token 超限和结构化诊断错误
保留独立失败记录。M4 评价器保留补丁范围、检查器和回归门禁。

Phase 9 对原 78 会话进行复核，发现旧生成客户端的字符串转义导致 74 次首次执行语法错误；每个会话后来均真实复现原失败。本轮已修复生成脚本并增加回归测试，旧会话数据保持原样。见 [失败案例分析](failure-case-analysis.md)。
