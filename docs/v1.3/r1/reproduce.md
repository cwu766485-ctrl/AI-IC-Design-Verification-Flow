# 隔离复跑

在仓库根运行。使用独立 Python 3.12 环境，安装仓库测试依赖，准备 bwrap、Icarus 和 vvp。OLD 指向原 V1.2 合成 transfer trial。新集可单独执行，无须 OLD。旧 PIN 的探针和预算脚本来自随附执行包，在干净 PIN 树执行。预测沙箱只挂公开包和白名单模块。每个 run 仅使用一次。

```bash
set -eu
umask 077
D=$(mktemp -d)
python -m pytest -q tests
python -m tools.v13.legacy "$OLD" "$D/r1"
mkdir "$D/r2"
cp -r "$D/r1/public" "$D/r1/truth.json" "$D/r2/"
for i in 1 2; do
  python -m tools.v13.isolate "$D/r$i" "$i"
  python -m tools.v13.evaluate "$D/r$i" "$D/out$i" "$OLD"
  python -m tools.v13.audit "$D/r$i" "$D/out$i" "$D/r1"
done
python -m tools.v13.challenge "$D/r3"
python -m tools.v13.isolate "$D/r3" 3
python -m tools.v13.evaluate "$D/r3" "$D/out3"
python -m tools.v13.audit "$D/r3" "$D/out3"
```

对比 gates.json 的正反序预测摘要。时间和进程峰值不参与一致性比较。原始位置、修复、波形、仿真日志和本机路径只留本地。
