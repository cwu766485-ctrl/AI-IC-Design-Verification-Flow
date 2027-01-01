# AICFlow V2.1

V2.1 从固定 RTL-Repair 工件尝试双模型修复。Astra ultra 负责规划，Sol medium 生成候选。候选先通过原作者公开试验，再以 SHA-256 封存后提交给独立短帧台架。

在 AXI Stream Adapter S3 上，模型补丁通过作者台架。Icarus 和 VCS 均在独立短帧台架上发现失败。因此此版的候选属于公开通过、额外验证失败。

- [原始资格](results/axis-vcs-baseline.json)
- [模型候选和用量](results/axis-v21-selection.json)
- [Icarus 独立复验](results/axis-v21-short-frames-iverilog.json)
- [VCS 独立复验](results/axis-v21-short-frames-vcs.json)

这是从已有回执重建的版本快照。固定工件提交为 `71e1afc0b9a2327d008b46acd415cf3f0343a938`。使用 `python -m tools.axis_repair_pilot --help` 查看候选生成和离线复算入口。重型命令通过 `./aicflow guard` 启动。
