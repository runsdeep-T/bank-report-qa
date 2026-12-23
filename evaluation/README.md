# 实验记录

[人工核对的标准值](gold.json) 覆盖 8 道单家银行查询和 2 道跨行比较，共核对 28 项次。标准值与问答程序分开存放。答题引擎只接收问题。

| 轮次 | 逐题记录 | 逐块明细 | 运行指令 |
| --- | --- | --- | --- |
| 首轮 | [9/10](first-run.md) | [JSON](first-run.json) | `python evaluate.py --first-run` |
| 修正后 | [10/10](results.md) | [JSON](results.json) | `python evaluate.py` |

在仓库根目录执行上述命令。复测是对同一批题的回归验证。JSON 中的 `prediction.hits` 是入选证据，`prediction.baseline` 是无公司、指标筛选的融合前 5 块，`checks` 记录每家银行的数值和证据核对结果。
