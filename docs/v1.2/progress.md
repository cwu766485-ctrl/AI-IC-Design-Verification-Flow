# V1.2 收口续做记录

起点 `75fe254`，原 RC `4538f22c2eaea4d6b036df02f073431697641cd4`。原 19–21 已有有效回执，保留原结果；Phase21 FAIL 不重跑。新建独立私有收口目录 `/var/tmp/aicflow-v12-closure.OZ0nz0vM`。原工作树用户提供两份任务书保持原样，V1.2 工作树保存任务书副本。真实模型及盲测授权为 0。

| 阶段 | 已有状态 | 收口动作 |
|---|---|---|
| G19 | PASS，451项及六题原结果复现 | 复核旧回执 |
| G20 | P1 封签完成，正式六题评价未消费 | 原 P1 固定一次独立覆盖评价 |
| G21 | FAIL，Task02 681，首两包 MISS | 原回执归因，不换静态组 |
| G22 | 未执行正式契约验证 | 300 合成文本先冻结；实现结构化解析和核验 |
| G23 | 未冻结 R13 主组 | 固定 R11 回退、契约动态验证、明确等待时静态回退；同池 E5 |
| G24 | 原历史回执可用 | 独立重放与受控索引 |
| G25 | 无授权 | 只读计划、资格负例 |
| G26 | 无授权 | 写协议，禁止访问保留题 |

原 Phase20/21 运行时代码、协议和生成清单继续冻结，新的契约与 R13 入口独立注册。不得因为原六题成绩调整 P1、静态模式或选择最佳消融。语义模板开发/挑战按模板家族划分，预先冻结后实现解析器。当前挑战属于模板外合成测试，没有独立人工盲审。

## 收口进度 · 2026-12-20

正式 P1/R13/E5 生成提交 `4a4493f`，固定后的独立评价工具提交 `6e2549a`。正式评价一次，结果冻结后只运行独立验证，不重跑评价。详见 `gates.json` 的回执摘要、`REPORT_CN.md` 与阶段报告。

| 阶段 | 判定 | 证据与首个失败 |
|---|---|---|
| G19 | PASS | 451/451，18 次原查询、全部六题原排名一致 |
| G20 | FAIL | 原 P1 7235 项，召回 79.29%，可见前沿上界 79.29%，种子不可达及图区间缺失 |
| G21 | FAIL | 首次冻结的 Task02 681，无相关语义组，首两包和第三包 MISS |
| G22 | FAIL | 同义原五例 4/5，微例 0/20 真违例晋级；模板外文本全通过但缺独立盲审 |
| G23 | FAIL | R13 Top-1 1/6、Top-5 3/6、MRR 0.3147；保留与专项线未达；独立 18 回复一致 |
| G24 | PASS / NO_DEMONSTRATED_GAIN | 1636 行次及 70,585 字节、22 次网关复现，新索引无额外下降 |
| G25 | PLAN_ONLY_VALID / BLOCKED_OFFLINE_GATE | 计划与合成资格判定；真实授权 0 |
| G26 | PROTOCOL_ONLY | 九题封签未开，真实独立数据未测 |

独立隔离验证通过，冷缓存和热缓存反序复现全部主组。补充独立重放的 syscall trace 审计 13,153 次文件打开尝试，禁区匹配计数均为 0。bubblewrap 首次因本机版本不支持 `--clearenv` 而退出；改用 subprocess 显式环境变量成功。未修改任何运行时或正式评价。报告与 ZIP 含脱敏汇总。

### 本机变量映射

以下为可信机的本地续做信息，不纳入脱敏反馈 ZIP。

| 变量 | 路径 |
|---|---|
| RUN | `/var/tmp/aicflow-v12-closure.OZ0nz0vM` |
| DEV_CATALOG | `/var/tmp/aicflow-v11-phase8/ready/catalog.json` |
| BASE | `/var/tmp/aicflow-v11-phase16r-final` |
| OLD_AUDIT | `/var/tmp/aicflow-v12.yrynSrbw/audit` |
| OLD_GEN | `/var/tmp/aicflow-v12.yrynSrbw/generation` |
| SUPP | `/var/tmp/aicflow-v12.yrynSrbw/supplemental` |
| DEV_ANN | `/var/tmp/aicflow-v11-phase8/ready/development-annotations.json` |
| DEV_DESIGNS | `/var/tmp/aicflow-v11-phase16g-designs.json` |
| PY_ENV | `/home/ray/.local/venvs/nmaforge-py312` |
| PY_DEPS | `/var/tmp/aicflow-v10-phase8/v11-probe-env/lib/python3.12/site-packages` |
| RUND | `/var/tmp/aicflow-v11-phase17-efficiency-01` |
| HIST_FIRST | `/var/tmp/aicflow-v11-phase17-cd-01` |
| OLD_PLAN | `/var/tmp/aicflow-v11-phase17-round6-plan.json` |
| OLD_EVAL | `/var/tmp/aicflow-v11-phase16r-evaluation/summary.json` |
| PREVIOUS_STATIC | `/var/tmp/aicflow-v12.yrynSrbw/evaluation/summary.json` |
| RC_TESTS | `/var/tmp/aicflow-v12-4538f22/baseline-tests.xml` |
| RC_REPLAY | `/var/tmp/aicflow-v12.yrynSrbw/replay.log` |
| RC_EVAL | `/var/tmp/aicflow-v12.yrynSrbw/base16r-eval/summary.json` |

独立私有收口输出包括 `r13-gen`、`r13-verify`、`r13-isolation`、`sandbox-run/verified`、`contracts`、`evaluation`、`old-replay.json`、`replay.json`、`historical-verdict.json`、`final-tests.xml` 和 `verdict-final`。已消费原正式评价，不覆盖目录。

### 最终回执摘要

全量回归 548/548，0 fail/error/skip。

| 私有回执（RUN 下） | SHA-256 |
|---|---|
| `r13-gen/freeze.json` | `bc86f502b26b665f477cc101c1d8ea1ed2450c810422f4a9d63ae318ebbf0cda` |
| `r13-verify/freeze.json` | `4bc1c5e012c2f07443dc1d84bcce54b21889458d445c9d5c830117728d9cb069` |
| `r13-isolation/freeze.json` | `7bb1ac5fa6081a6dc4fe204df1df3dad7212dd38eeeebb07d60c90cb9c52fe22` |
| `sandbox-run/verified/freeze.json` | `b35a5e56547e51c80fc204f464eb08b18f694e0fb203d77763951a6ebf3baca8` |
| `evaluation/freeze.json` | `e3a78ed59d1443dc52d3840e1eb20b36bf93441bf01044ab64b6c705cb545933` |
| `evaluation/consumption.json` | `da246ae52be4d581bfd84762b772d0d0cc6b0c27f83c2f63d0e614370d5f3f51` |
| `contracts/summary.json` | `1315733a9bbe1689a0be66e4dab9beabcbe0d8854470a6eb025469c433c6e741` |
| `replay.json` | `e3c2c4a2beb6af4688f895962d49ab3aa32d2cca900329f92ae368c60d6bf720` |
| `historical-verdict.json` | `478fbf16cb8a53632bab7efb090288b9bc2b82c8c5a273906a4537573fdcf86e` |
| `final-tests.xml` | `a145f20bfb639433bfcdb3f3e5762c8a0e30fd737f344c7129a6057190a47fbd` |
| `verdict-final/gates.json` | `4aff33dc638c3e2bba5de0e632823960e86baa35b4ae35c141090910ad0556ab` |
| `verdict-final/plan-only.json` | `b23e53c1bcd39020b096b0079b9a61409938192bfebf464af3cdfedf95a4ceab` |

### 收口反馈包

仓库外文件 `/home/ray/workspace/AICFlow_V12_Offline_Feedback.zip`。

- 包含 30 项白名单文件，46,269 字节，解压及 CRC 与逐文件内容检查全部通过；私有路径与凭证格式检查通过。
- 包内容版本 `6457023d41231ea6e8524a7466847edf73be17fc`。
- ZIP SHA-256 `a294e786d972d79a179addbe5b11368ee73b79d4cd73f338e8ff2ad2a74d2494`。
- 本机生成及验包回执 `RUN/feedback-verification.json`。

至此本轮离线任务收口，保留 G20–G23 的有效失败，未开启 R14，未启动真实 Agent 或访问保留题，未推送及打标签。

## 2026-12-20 · 补充收敛检查

预登记 `c84880c`，方法和数据生成器 `9f8be54`，隔离预测 `4c2c2d1`，评价 `428f9fa`，补充诊断 `4164d63`，最终测试代码 `9ab405b`。本轮只新增合成研究，正式六题已消费回执只读检验，九题未打开。未新增真实会话、模型训练、私有 DUT 仿真或正式算法版本。

本机留存目录 `/var/tmp/aicflow-v12-transfer.zwlSBIJy` 权限 0700。其下 `trial` 包含公开包、仿真真值、正反序预测、评分和归因。使用 `export RUN=/var/tmp/aicflow-v12-transfer.zwlSBIJy/trial`、`export PATH=/var/tmp/aicflow-v12-transfer.zwlSBIJy/oss/bin:$PATH`，以及 `export PYTHONPATH=/var/tmp/aicflow-v10-phase8/v11-probe-env/lib/python3.12/site-packages`。本机 Icarus 已验证可编译及运行。详情见 [补充报告](transfer/REPORT_CN.md) 和 [只读复核命令](transfer/reproduce.md)。

受限沙箱内 592/593，空环境启动 Bash 时系统改写 PATH 使原环境测试失败。原生环境未改测试复跑 593/593，再加 11 项输入与仿真防护用例，最终 V1.2 本地工作树 604/604，零失败、零错误、零跳过。最终 `final-tests.xml` 的 SHA-256 为 `c8a38560f1c49981ff748d28ff8cd62987afea46cb0f48b56e60303ded502b15`。
