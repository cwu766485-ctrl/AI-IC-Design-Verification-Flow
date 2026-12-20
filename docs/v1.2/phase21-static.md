# Phase 21 无波形静态检索与证据交付

2026-12-20。正式方法固定为 `bidirectional`，同一个 P1 池上对比关闭静态策略、仅反向和双向检索。实现 `runtime/v12/static_localization.py` 与 `runtime/v12/session.py` 沿用现有 HardwareDebug、精确引用及 E5 查询预算。冻结后由 `tools/v12/static_evaluate.py` 独立读取开发标注。

**G21 研究门槛 FAIL。** 以下是初次冻结的正式结果，未针对开发标注重新调权或替换方法。

| Task02 项目 | 关闭 | 反向 | 双向（正式） |
|---|---:|---:|---:|
| 全池候选 | 838 | 838 | 838 |
| 静态支持区间 | 0 | 165 | 165 |
| 首相关排名 | 681 | 681 | 681 |
| 首相关语义组末位 | 无 | 无 | 无 |
| 前 200 相关召回 | 0% | 0% | 0% |
| 前两次精确相关引用 | MISS | MISS | MISS |
| 前两次序列化字节 | 26,506 | 26,204 | 26,485 |
| 精确引用错误 | 0 | 0 | 0 |

原池 830 项，第 299–830 为零分尾部；基线首相关排名 681，P1 新增 8 个区间。Task02 公开检查器确认等待掩码选中的活动状态；运行时从失败消息取得操作并通过公共掩码与端口绑定解析出一个等待锚点。日志中有 51 条可能请求，缺唯一 ID，保持 AMBIGUOUS。反向、正向遍历均达到 6000 次检查上限。正向解析出 19 个公开输入锚点，包含请求字段和控制。当前方法覆盖 165 个控制区间，仍未包含与标注相交的语义支持项，首相关项维持原 681 位。

| G21 判据 | 结果 |
|---|---|
| 首相关语义组末位 ≤200 | FAIL；无受支持语义组 |
| 前两次标准请求至少一个精确相关引用 | FAIL |
| 前 20 挑战目标 | FAIL |
| 五个有波形任务启用静态后候选顺序逐项相等 | PASS |
| 六题三种方式引用错误 | 0，PASS |
| 独立预算内定向查询 | 11,334 字节，0 引用错误，MISS；独立统计 |

静态返回只含 STATIC_HYPOTHESIS，未知值、跨域路径与请求身份没有被标为已发生的内部违例。前 200 资格已丢失，因此两次标准请求无法获得该相关区间；新增诊断页也未命中。本轮实际未发现前 200 已命中但交付遗漏的 Task02 候选。因基线本身仍保留相关区间，继续扩大区间或调整历史同分顺序没有充分语义依据。

### 复现

私有冻结生成 `/var/tmp/aicflow-v12.yrynSrbw/generation`，独立评价 `/var/tmp/aicflow-v12.yrynSrbw/evaluation`。脱敏汇总 [static-ranking.csv](static-ranking.csv)。

```bash
export PYTHONPATH=/var/tmp/aicflow-v10-phase8/v11-probe-env/lib/python3.12/site-packages
RUN=/var/tmp/aicflow-v12.yrynSrbw
READY=/var/tmp/aicflow-v11-phase8/ready
python -m tools.v12.offline generate --catalog "$READY/catalog.json" \
  --baseline /var/tmp/aicflow-v11-phase16r-final --audit "$RUN/audit" \
  --output "$RUN/new-generation" --cache "$RUN/cache16r" --jobs 2
python -m tools.v12.static_evaluate --frozen "$RUN/new-generation" \
  --annotations "$READY/development-annotations.json" \
  --designs /var/tmp/aicflow-v11-phase16g-designs.json --output "$RUN/new-evaluation"
```

补采方案见 [observation-request.md](observation-request.md)。本次到 Phase 21 为止，无新模型会话、无真实 DUT 仿真。Phase 22–26 未开始，Phase 23 的六题正式召回评价尚未执行。

生成冻结 SHA-256 `6377431e22d06f824d96c0fc8c93ac3c5ddf569fa002dcb8e87c946d21385203`；评价冻结 SHA-256 `8ba6ef1fa363b604180749d6a57bd81a17463b4c128f190a166cd9a37c65a269`。正式生成对应运行时提交 `f47f89e`，后续补充对照与测试没有改动正式运行时。

现有静态图路径沿明确端口跨层次并检查可知位段，寄存边没有动态时钟采样，跨域可解释性仍有限；所有静态晋级均保留不确定标记。方向和路径长度只说明结构上可能关联。请求侧字段较多以及遍历触顶使本轮双向交集的区分度有限，这些问题作为后续独立研究依据保留。
