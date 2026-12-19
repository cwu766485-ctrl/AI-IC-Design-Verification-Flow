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

## 六任务矩阵复现

在可信侧准备私有任务目录清单（每个条目包括 challenge_id、origin、config、source_trial、packet_sha256、regression_plan_sha256），以 `runtime.experiment_plan` 生成完整匹配计划。随后执行以下命令，所有参数中的输入和输出路径均应位于可信侧工作区之外。

```bash
python -m runtime.campaign --root "$campaign_root" --plan "$plan_json" \
  --tasks "$private_task_catalog" --key-dir "$private_key_dir" --concurrency 2
python -m runtime.evaluate_campaign --root "$campaign_root" \
  --key-dir "$private_key_dir" --cache "$private_validation_cache" --concurrency 2
python -m runtime.campaign_results "$campaign_root" \
  --output "$private_normalized_results"
```

评审者另行使用 `runtime.semantic_score.anonymize`、`record_judgment` 和 `join_judgments` 固化语义评价；`campaign_results` 可通过 `--review-batch` 和 `--rubric` 导入受信任的评审收据，并输出统一预算统计 `budget_strata`。`--include-budget-exceeded` 仅针对探索性评价，执行资格仍保持 BLOCKED。评价器的缓存与封签、验证计划、仿真器指纹及候选源码绑定。

本轮实际运行保存在可信侧 `aicflow-v10-campaign`、`aicflow-v10-supplement`、`aicflow-v10-supplement-repeat`、`aicflow-v10-retry`、`aicflow-v10-retry-cache`、`aicflow-v10-unified`、`aicflow-v10-unified-retry` 私有目录。产品回归原始记录位于 `aicflow-v10-product` 及专用 Ubuntu 私有快照目录。运行时产生的私有原始数据、答案和源码没有加入 Git。

## Phase 8–10 工件与再审核

本机可信侧 `/var/tmp/aicflow-v10-phase8` 保存五文件 DV 补丁、四份独立快照、完整 VCS/URG 日志、三个挑战重新验证、源保全清单及审计聚合；既有 78 会话仍保留于原目录。以同一 `23715fde` 归档、相同私有补丁和冻结代表性候选进行 `make -C dv/uvm/sim uvm_compute_cluster_regress COMPUTE_CLUSTER_UVM_SEEDS='20261025 20261026 20261027' COMPUTE_CLUSTER_UVM_OUT=<独立目录>` 及 [产品验证清单](nmaforge-coverage-closure.md) 中其它入口。原产品工作树未修改。

不重复请求模型即可运行审计：

```bash
python -m runtime.integrity_audit "$private_normalized_results" \
  --roots-parent "$private_campaign_parent" --product-hashes "$private_product_rtl_hashes"
```

输出只有脱敏聚合。`private_product_rtl_hashes` 为 task ID 到该任务封签 RTL 相对路径及实际产品文件 SHA-256 的字典。真实产品验证以完整测试快照与候选源码哈希绑定。
