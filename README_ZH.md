# AI IC Design Verification Flow

AICFlow 是数字集成电路 RTL 的验证引导修复流程。它使用公开契约、RTL 结构与仿真证据筛选候选，再由隔离的评估端评分。

V2.9 本地工程候选以同步 FIFO 开发验证为范围。548 项 Python 回归通过。已见四臂对照均在预算内解决同一个 FIFO 故障，选中同一补丁。正式项目隔离盲评尚未建立。

- [架构](docs/v2/V29_ARCHITECTURE.md)
- [复算和执行命令](docs/v2/V29_REPRODUCE.md)
- [阶段性研究报告](docs/v2/V2X_FINAL_RESEARCH_REPORT_CN.md)
- [交付级别和限制](docs/v2/V29_RELEASE_CHECKLIST.md)
- [English README](README.md)
