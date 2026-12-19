# V1.0 可复现性

代码从 M4.1 abff293 继承。运行
`python -m pytest -q tests` 执行全部原 Python 和新增测试；测试
中的 synthetic agent/command 只验证合同，不计入真实模型或 EDA
实验。真实 Pilot 使用本地 Codex CLI 0.173.0-alpha.4.1、
ChatGPT 登录及 VCS V-2023.12-SP1_Full64。

真实评价器私有工件保存在本机如下目录：

- /var/tmp/aicflow-m41-private：六任务封签、配置、私有答案和回归
- /var/tmp/aicflow-v10-audit：权限及 VCS 连接诊断
- /var/tmp/aicflow-v10-pilot：超预算预试验
- /var/tmp/aicflow-v10-matched：正式 A/B 独立试验、冻结、评分、回归、
  语义审查以及 36 次计划

这些目录不属于 Git 仓库。保留私有哈希封签、CLI 事件、启动记录、
原始诊断、候选补丁、回归和 review receipt。公开报告中的哈希
可与原始私有文件进行校验。

新的重复执行必须建立全新 trial 和 A/B workspace，不复用上述
已有目录、会话或响应。调用
[Agent Runtime 方法](independent-agent-runtime.md) 中的命令，
用已知合法认证与预算进行。不需要购买额外服务；未确认账户
额度或费用时不要启用新模型批量执行。现有 M4 CLI 的
score/validate 必须在两个正式独立响应冻结后执行。
