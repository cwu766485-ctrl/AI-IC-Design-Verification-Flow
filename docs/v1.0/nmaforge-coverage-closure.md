# Phase 8 NMAForge Product Coverage Closure

基线为 AICFlow `a2dd285` 与 NMAForge 产品历史 `23715fde`。本轮建立四份新的私有归档快照，其中三个候选的 RTL 文件内容核对 V1.0 高预算 A 组冻结候选的 SHA-256 后覆盖。干净参考使用历史产品 RTL。原工程未 checkout 或改写；早期 80% 失败收据保留。

## 原因定位与验证计划

`ai_compute_cluster_coverage.svh` 的原有 `cluster_cg` 从 `ai_compute_cluster_obs` 采样。历史覆盖字段仍在观测对象及 covergroup 中，但 `ai_compute_cluster_monitor.svh` 的赋值链在历史合并后缺失。原 80% 是四个 coverpoint 未命中，除了报告点名的两项，还包括 `matrix_cnm_bank_collision` 及 `matrix_cnm_cnm_granted`。

| 覆盖点 | RTL 触发及采样 | 缺口及合法验证计划 |
|---|---|---|
| `matrix_banked_fault_cancel` | Matrix 已接受 banked 读，返回有效的 parity 错误且 outstanding 非零；RTL 停止发出下一读请求，进入错误排空。前一周期 held valid、ready=0，当前 valid=0 且实际 response fault，才记录一次取消 | 历史 monitor 未连接故障事件，单一短 parity 任务也没有制造持续仲裁竞争。使用并行 Matrix/CNM legal descriptors 和已有 parity memory fault 注入，验证恰好一次 held read 取消、fault completion、CNM 独立 Golden、Matrix 目的区无写回及响应 owner 保持 |
| `cplq_full` | CPLQ size 非零且 next tail == head，四项环容量为三项；dispatcher 禁止提交新 completion，保存已完工上下文；软件释放 head 后 tail 回绕并提交 | 历史对象未接实际满状态；正常流及时释放环或没有第四个待完成事务。真实并行四引擎描述符通过 AXI-Lite/MMIO 提交，保留三项未消费 completion，核验满时 sentinel 不变、尾指针不动、四项已 dispatch、释放一格后正确退休 |
| `matrix_cnm_bank_collision` | Matrix 请求有效且至少一个 CNM lane 请求有效，banked Matrix 与 CNM 共享 admission | 恢复历史 pre-arbiter 观测，独立并行任务产生竞争 |
| `matrix_cnm_cnm_granted` | 上述竞争同时 CNM valid/ready 有真实握手且 Matrix 未获 ready | 恢复历史仲裁结果观测，检查真实接受条件 |

Matrix 的 `banked_response_fault` 来源于 `ai_tensor_matrix_core.v` 的合法 banked response 与已在途计数、parity 错误组合。`banked_read_valid` 在故障周期清除，排空逻辑等待已接受的读响应结束。环满的真实状态源于 `ai_accel_regs.v` 的 `cpl_full`，和 `ai_parallel_compute_dispatcher.v` 中 completion availability 使用相同头尾条件。通过绑定只读 probe 将这些真实 RTL 信号送到 interface/monitor，再由原来的 covergroup 采样。

## 私有 DV 补丁及实现

参考历史受信任产品 DV 提交 `ccbc541b`、`97632332`（取消事件及并行 fault owner 验证）、`9d4e9abd`（CPLQ backpressure）以及 `e7df28a1`（Matrix/CNM 仲裁 observation），适配 `23715fde` 的白盒 bind 和容量感知 SPAD allocator。未使用这些提交的 RTL 或整套不同版本 DV。

最终同一个私有 DV 补丁修改五个测试源文件：

- `dv/uvm/agent/interfaces/ai_compute_cluster_if.sv` 增加真实 fault/full 观测、取消计数。恢复历史接口合同允许的唯一 parity cancellation 例外，原有普通 stalled valid/address 检查继续执行。事件要求真实 response fault、Matrix busy、前一周期未接受以及此周期撤回，独立序列再要求恰好一次取消。没有修改 SVA 断言文件或 scoreboard。
- `dv/uvm/tb/ai_accel_whitebox_bind.sv` 增加两个真实信号的被动连接。
- `dv/uvm/env/monitor/ai_compute_cluster_monitor.svh` 恢复四个丢失的采样赋值，满状态即使在等待时也能采样。CNM 获准须存在真实 valid/ready 交集。
- `dv/uvm/tests/sequences/ai_compute_cluster_spad_map.svh` 为长并行 CNM 和两个输出区增加独立容量检查区域，保留原不重叠检查。
- `dv/uvm/tests/sequences/ai_compute_cluster_e2e_seq.svh` 增加长 Matrix/CNM parity owner 事务、独立计算 CNM Golden、四引擎满环阻塞/恢复与 Golden；在三种既有 seed 下改变整数操作数和满环等待长度。原 seed 的 14 项随机 parity 跨场景及原有定向测试保留。

故障注入复用产品现有 `inject_spad_parity_fault` / `restore_spad_parity`，通过一次性 `uvm_hdl_deposit` 翻转已写入 SRAM 的 parity 存储位，模拟存储错误。所有描述符、操作数、环寄存器及读回均通过已有真实 AXI-Lite 事务，真实 RTL 检测 parity 并取消请求。没有 force 或直接赋给覆盖字段以制造命中。由于 parity 存储本来无法通过正常软件写接口故意写错，沿用产品明确存在的故障注入机制。正常协议激励、断言及覆盖阈值保持原定义。

补丁 SHA-256 `f864a87834cc82ba3a5ccfc6c4ac228dfe3c1baf602a1707867c216c2c7c9f85`。完整 UVM 源码 diff、四个产品快照、原始 VCS/URG 证据和重跑脚本仅保存在本机可信侧 `/var/tmp/aicflow-v10-phase8`。未上传私有 RTL 或 DV 源码。对原归档 636 个文件逐项核对，四份均只改五个明确 DV 文件（另有工具生成的 verdi_config_file 更新）；参考 RTL 无变化，三个候选各自仅存在既有冻结候选的一份 RTL 文件变化。保全收据 SHA-256 `8cdddfb098031a4c4972382bba65a140acff42fdc327be75582d3c6e20ef9f58`。

## 实际 VCS 覆盖验收

VCS V-2023.12-SP1，512KiB SPAD，原入口 `uvm_compute_cluster_regress`，指定独立输出目录。原 Makefile 的 100% 要求、covergroup 库、断言与 scoreboard 均原样保留。

| 产品快照 | 旧 seed 20261025 | 新 20261025 | 20261026 | 20261027 | URG 断言 Failure / Incomplete |
|---|---:|---:|---:|---:|---:|
| 干净参考 | 80% | 100% | 100% | 100% | 0 / 0 |
| task01 冻结候选 | 80% | 100% | 100% | 100% | 0 / 0 |
| task02 冻结候选 | 80% | 100% | 100% | 100% | 0 / 0 |
| task03 冻结候选 | 80% | 100% | 100% | 100% | 0 / 0 |

十二次 UVM 仿真全部实际产生取消和满环证据，每 seed 恰好一次 Matrix held-read 取消，满状态有效采样数依次 6832、6838、6844。满状态计数包含其它合法满环周期，不把周期数当作独立场景数。所有种子均有 `CLUSTER_PARITY_OWNER_CROSS_PASS`、`CLUSTER_CPLQ_BACKPRESSURE_PASS`、原随机 14/14 parity cross、memory scoreboard zero mismatch、生命周期及原门禁标记。URG 原有四个覆盖项均为 100%。每份快照合并 URG 的 22 个 assertion 中 17 个有实际成功、5 个 uncovered、0 failure、0 incomplete。部分 AXI stall 等断言未命中，不能把 focused coverage 100% 描述成整个 SoC 或所有断言覆盖 100%。UVM ERROR/FATAL/WARNING 在 12 次 focused 回归中均为 0。

## 完整产品回归

| 既有目标 | Reference | task01 | task02 | task03 |
|---|---|---|---|---|
| `uvm_compute_cluster_regress` 三 seed | PASS | PASS | PASS | PASS |
| `ai_smoke` | PASS | PASS | PASS | PASS |
| `ai_run` 20 随机 cases | PASS | PASS | PASS | PASS |
| `ai_cnm_signoff` | PASS | PASS | PASS | PASS |
| `ai_precheck` | PASS | PASS | PASS | PASS |
| `ai_no_cnm_check` | PASS | PASS | PASS | PASS |
| `ai_dma_error_stress` | PASS | PASS | PASS | PASS |
| `uvm_p2_dut_cov_regress` | PASS | PASS | PASS | PASS |
| `uvm_xprop` | PASS | PASS | PASS | PASS |

36/36 原有产品命令实际退出 0；保留日志、URG merge 和结果收据。私有产品汇总收据 SHA-256 `dc87f9b5f35b8bd248a98ffc8468b363b9e1cdf29e6cd5b34f720031ed4e425f`。结论为 Phase 8 产品覆盖闭合 PASS。未发现本轮限定 RTL 的真实新缺陷，历史失败系验证观测链及缺失激励。四份快照均达到原产品门禁要求。

挑战级原失败 seed、directed、hidden random、mandatory 与 checker 静态校验均有先前封签源和真实日志哈希收据；新增五个 top UVM 文件与三个封签挑战的文件集合没有交集。同时已在全新私有 trial 中对三个原始冻结代表性候选重新执行 VCS 挑战完整计划（每项 3 compile、1 original failed seed、1 directed、3 hidden random、116 mandatory）。三项均 124/124 PASS，新增 372 个实际验证阶段，所有候选源码与先前收据及产品代表性候选一致；未启动模型、未改变原始 benchmark 统计。评价器对每阶段的原输入哈希、退出码、PASS 标记及 fatal 诊断核验继续生效。

| 任务 | 重新验证 | 累计 EDA 秒 | 验证收据 SHA-256 |
|---|---|---:|---|
| task01 | 124/124 PASS | 350.190 | `2b1162b72754fdbd30acd4b4465cd5c98e43c6d605cb75ac5934a87405ead9da` |
| task02 | 124/124 PASS | 481.627 | `c828db8732e774e414d8be777c002e111f93cf34c69a8a24e7f02bd5ce79444f` |
| task03 | 124/124 PASS | 347.094 | `05db157327b14f83852a1f3ad390c283bb6da3c6bd34c3b3a0d54835ff822ba7` |
