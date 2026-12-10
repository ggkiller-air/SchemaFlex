# 官方评测

此目录只放四个上游 Git 子模块和这份索引。SchemaFlex 的实现见 [code/schemaflex/](../code/schemaflex/)，启动和评分接入见 [code/adapters/](../code/adapters/)。

| 子模块 | 默认评测范围 | 项目接入代码 |
|---|---|---|
| [tau2](tau2/) | Telecom、Airline、Retail 共 2,449 题 | [bridge.py](../code/adapters/tau2/bridge.py) |
| [sopbench](sopbench/) | 7 个领域共 830 题 | [bridge.py](../code/adapters/sopbench/bridge.py) |
| [toolsandbox](toolsandbox/) | 515 个不提供 RapidAPI 工具的场景，上游全集 1,032 个 | [bridge.py](../code/adapters/toolsandbox/bridge.py) |
| [alfworld](alfworld/) | valid_unseen 可解的 145 个文字游戏 | [bridge.py](../code/adapters/alfworld/bridge.py) |

初次克隆后子目录可能为空。在仓库根目录执行 `bash scripts/setup.sh` 拉取固定提交并安装独立环境。ALFWorld 数据另用 `bash scripts/setup.sh alfworld-data` 获取。具体版本见 [configs/benchmarks.json](../configs/benchmarks.json)。
