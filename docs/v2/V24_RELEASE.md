# V2.4 工程收口 · 2027-01-01

V2.4 在 V2.3 基础上集成八类 Checker、候选接纳及回放工具。全仓 518 项 Python 测试通过，其中 54 项独立 Checker 测试。Icarus 和 VCS 在开发回归中一致定位 WB2AXIP 背压期间的 TLAST 翻转和 AXI 适配器的重复传输。

Ibex #907 的完整 E 组两次在原 350,000 token 上限内通过独立 HWE 评测，启用 V1.9 的配对也通过。VCS 复验保留与 Icarus 一致的封存补丁。R2 整组复测中 A 至 E 均通过。历史 Ibex #907 的另一个错误候选仍可被当前 Checker 放行。未见项目评测、全面协议覆盖和形式证明仍是开放的研究工作。

- [V2.3 工程收口](V23_RELEASE.md)
- [联合中文报告](V23_V24_RESEARCH_SUMMARY_CN.md)
- [R2 Ultra 诊断与预算复验](V23_V24_R2_COMPACT_RESULTS.md)
- [Checker 设计](V24_HARDWARE_CHECKERS.md)
- [Checker 测试](V24_CHECKER_VALIDATION.md)
- [接纳与开发集回归](V24_INTEGRATION_REPORT.md)
