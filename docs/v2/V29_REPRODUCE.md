# V2.9 复算说明

依赖见仓库 requirements-test.txt。V2.x 已用 Icarus 12.0、VCS V-2023.12-SP1 及 pyslang 12.2.0 验证。本轮 VCS 实际编译受许可证环境阻塞。Verilator 未安装。

    ./aicflow guard -- python -m pytest -q
    python -m tools.v29_report --results docs/v2/results --out /path/to/new-summary
    ./aicflow guard -- python -m tools.fifo_cost --tool iverilog       --corpus examples/fifo_public/study-corpus.json --output /path/to/new-cost
    ./aicflow guard -- python -m runtime.fifo_public check       --contract examples/fifo_public/contract.json --rtl examples/fifo_public/fifo.sv       --output /path/to/new-check --cache /path/to/public-cache

当前回执允许在不含 Git 元数据的源码归档中离线生成 summary.json 和 charts.csv，洁净目录重算与发布文件逐字节一致。完整测试请从 Git 检出执行；历史 Phase 17 测试读取 HEAD，纯源码归档实测为 547 通过、1 个因缺 Git 元数据而失败。需图片时安装 matplotlib 后加 --plot。任意新在线试跑先准备新的公开和隔离评估输入，再登记摘要并运行 tools.v28_fifo_pilot。已完成的臂以其终态文件为检查点；收到中断且无终态的模型请求可能已产生费用，保留工作目录并登记该次状态。独立评分 tools.v28_score 校验批次和冻结件，重跑时跳过有效终态，保留中断时的评分目录。

CirFix 资格使用 tools.v28_cirfix_qualify，指向 RTL-Repair 71e1afc 的本地快照并检查发布清单中的输入摘要。历史完整 FIFO 封存和评分复查见 [FIFO 复现命令](V25_V29_FIFO_ROADMAP.md)。当前已归档的独立台架仅用于开发回放。
