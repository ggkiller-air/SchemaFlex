# Schema 研究的开发集与盲测集

本次划分以主仓库 `27107c3` 的三套主实验清单为全集。每行对应一个可执行的 benchmark、领域和任务 ID，沿用上游顺序。开发集用于查看轨迹、调整 schema 和提炼经验。冻结生成器、schema、执行器与模型配置后，用盲测集做配对评估。读取清单只需要 Python 标准库。[开发集](dev.csv) · [盲测集](blind.csv) · [逐标签覆盖](coverage.csv)

| Benchmark | 领域 | 开发 | 盲测 |
|---|---|---:|---:|
| τ² | Telecom | 1,143 | 1,142 |
| τ² | Airline | 25 | 25 |
| τ² | Retail | 57 | 57 |
| SOPBench | Bank | 67 | 67 |
| SOPBench | DMV | 49 | 48 |
| SOPBench | Healthcare | 62 | 62 |
| SOPBench | Hotel | 97 | 98 |
| SOPBench | Library | 33 | 33 |
| SOPBench | Online Market | 86 | 86 |
| SOPBench | University | 21 | 21 |
| ToolSandbox | 手机助手，无 RapidAPI | 257 | 258 |
| 合计 | 11 个领域 | **1,897** | **1,897** |

## 如何读题型

`types` 是多标签字段。以“查询库存然后退货”为例，一道题可以同时涉及商品查询和退货。覆盖表按“领域 × 标签”计数，共 169 项。一道题可以出现在多行统计中。运行器只从清单读取任务 ID，标签、历史标记和分组均不进入模型输入。

| 领域 | 题型的依据 | 始终在同一侧的分组 |
|---|---|---|
| Telecom | 报障类别、故障成因、叠加故障数和客户 persona | 同一报障类别、同一组故障，忽略故障顺序和 persona |
| Airline、Retail | 客户请求、上游评分定义中的工具种类、评分方式。Airline 的请求按意图标注，Retail 的请求按客户描述中的关键词标注 | 共享客户身份、相同客户已知信息、相同订单号或高度相似的请求文本，按传递关系归并 |
| SOPBench | 各领域上游定义的业务目标，如预约、借书、申请助学金 | 同一目标内，相同客户开场，或相同初始数据库、客户已知信息、约束和参数 |
| ToolSandbox | 操作主题、上游交互类型、干扰工具或名称混淆变体、冻结 schema 的专用或通用执行路径 | 同一基础场景、工具增强变体，以及共享上游场景名词干的多轮或改写场景 |

划分先保留开发样例，再按组分配，令每个领域的两侧相差至多一题。此次预选的 15 题、已公开的 3 道主实验冒烟题、Telecom 的历史 strat90 全部在开发侧。Retail 有 40 题需要自然语言断言裁判，开发和盲测各 20 题。ToolSandbox 使用通用流程的 204 题中，开发集有 101 题，盲测集有 103 题。

**覆盖例外。** 全部 169 个标签都能在开发集观察到。159 个标签也有独立的盲测样例。其余 10 个标签各只落入一个独立组，其中包括 Hotel 的查询预订和查询空房、Healthcare 的查询服务提供者、Retail 的修改待处理订单支付方式。University 的助学金申请有 7 个 ID，共用同一段开场，整组在开发侧。全部例外可在覆盖表筛选 `blind = 0` 查看。

**历史接触。** 盲测从本次划分起生效。Telecom 有全量历史实验，ToolSandbox 的历史工作流包含部分具体场景描述。ToolSandbox 旧 54 题中，36 题在开发侧，18 题在盲测侧。精确重叠在 `prior` 列标为 `paper54`。分析结果时可分别统计历史清单重叠、专用 schema 和通用 schema 的子集。[历史生成记录](../../../docs/history/schemagen.md) · [方法与来源](../../../docs/method.md)

## 离线查看清单

在仓库根目录运行。下例只列出题数。

```bash
bash scripts/run.sh --experiment ours --split dev --list
bash scripts/run.sh --benchmark tau2 --domain retail --split blind --list
```
