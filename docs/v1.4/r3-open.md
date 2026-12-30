# R3 开源 RTL 迁移队列

## 来源与边界

三个独立上游项目各取一个自包含模块。选取依据是公开许可、可固定的单文件版本、可用 Icarus 离线运行以及能独立编写行为判据。每个模块预先登记 6 个不同的单行突变，每个位置有原名和改名两份呈现。共 18 个注入位置、36 份输入。两种命名按同一故障配对。没有使用历史真实缺陷、用户设计、修复提交或本地开发分支。只验证下表列出的参数和观测端口。单个模块不能代表整个项目或任意 IC 设计。

| 上游及固定文件 | 许可 | 本地配置与公开观测 | 每份公开 / 额外检查点 |
|---|---|---|---:|
| [alexforencich/verilog-axis](https://github.com/alexforencich/verilog-axis/blob/48ff7a7e2ef782cf778d47910cf85835c64b1bce/rtl/priority_encoder.v) | 文件内 MIT | WIDTH=8，最高有效位优先，观察独热输出 | 48 / 96 |
| [olofk/serv](https://github.com/olofk/serv/blob/f200eb2ed7b69ac1c6b8eddd47654522aeee5ce8/rtl/serv_alu.v) | [ISC](https://github.com/olofk/serv/blob/f200eb2ed7b69ac1c6b8eddd47654522aeee5ce8/LICENSE) | W=1，观察串行运算结果位 | 160 / 280 |
| [ZipCPU/wb2axip](https://github.com/ZipCPU/wb2axip/blob/2e8d3bc2d26ddc33d1881022a2a2b9d3f0c16b9b/rtl/skidbuffer.v) | 文件内 Apache-2.0 | DW=8，OPT_LOWPOWER=1，OPT_OUTREG=1，观察输出数据 | 100 / 180 |

本地派生件保留源文件版权和许可说明，补入 SERV 的许可证文本，附加本地改动提示。配置默认值在原行替换，便于静态展开与仿真一致。skidbuffer 省略未启用的 FORMAL 检查器，保留原始行号。改名只处理语法标识符，注释及许可信息仍在，不能据此声称项目身份完全隐藏。仓库和反馈包不包含上游源码、派生 RTL 和原始测试激励。

## 独立参考与隔离

- 编码器在 255 个非零请求中固定洗牌，前 48 个作为公开输入，后续 96 个作为额外验证。参考取整数最高有效位对应的掩码。无请求时该端口无有效语义，未纳入。
- 串行 ALU 每个事务先用关闭使能的一拍初始化进位，再低位优先输入两个数的低 8 位。参考在整数域执行加、减、异或、或、与，截取低字节后逐位核对。无独立硬复位。未启用比较寄存器路径。该组只覆盖运算前缀。
- 背压缓冲每组先同步复位，随后执行 8 轮源端尝试和接收端控制，最后两轮请求排空。源端遇到停顿时保持数据直到被接收，具体接收时刻可受故障影响。参考依据容量为 2 的先入先出队列计算时钟沿后的数据，空队列输出为零。未单独核对输出有效位或上游接收信号，部分控制故障可能不可见。
- 同模块所有位点共享登记激励。公开与额外验证的完整事务或序列互斥，单拍值与操作类型可重复。改名后复用相同事务。额外检查与公开检查共用参考语义，不能视为独立开发的第二个验证器。
- 正确件的两种命名及两种激励在开发预检中共完成 12 次 Icarus 运行，所有检查点匹配 Python 参考，pyslang 展开无错误。预检未运行故障件。正式批次由总流程统一生成、隔离和计分。未激活、超预算或无法判断的输入均须保留。任何测试通过都仅限所施加的激励。

## 下载到新缓存

在研究工作树根目录执行。仅准备四个指定公开文件，核对完整摘要后才进入独立的离线实验。设定 AICFLOW_R3_UPSTREAM 为已有缓存时无需下载。不要将整个缓存、生成器、位点清单、额外检查器或正确件挂载到推理侧。

```bash
set -euo pipefail
umask 077
export AICFLOW_R3_UPSTREAM="$(mktemp -d)"
python -B - <<'PY'
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
import json, os
root = Path(os.environ["AICFLOW_R3_UPSTREAM"])
cfg = json.loads(Path("configs/v1.4/r3/open.json").read_text())
for p in cfg["projects"].values():
    prefix = "https://raw.githubusercontent.com/" + p["repo"] + "/" + p["commit"] + "/"
    files = [(p["file"], Path(p["file"]).name, p["sha256"])]
    if "notice_file" in p:
        files.append((p["notice_file"], "serv-LICENSE", p["notice_sha256"]))
    for path, local, expected in files:
        with urlopen(prefix + path, timeout=40) as response:
            data = response.read()
        if sha256(data).hexdigest() != expected:
            raise ValueError("upstream drift")
        with (root / local).open("xb") as out:
            out.write(data)
PY
python -B -m pytest -q tests/test_v14r3_open.py
```

单测使用自制微例和事务，不读取上述四个文件。实际运行时由 tools/v14r3/open_set.py 依据 configs/v1.4/r3/open.json 再次校验。若缺依赖或摘要不匹配，应标为阻塞并记录原因，不替换上游版本或减少分母。
