# 主实验的领域 schema

一份领域 schema 由同一环境中的任务共享。τ² 和 ToolSandbox 各用一对 JSON 描述任务族与子任务。SOPBench 每个领域用一个约束模板文件。运行清单记录实际加载文件的 SHA-256。

| Benchmark | 领域 | 运行时读取 |
|---|---|---|
| τ² | Telecom、Airline、Retail 各一份 | [telecom_compiled/](telecom_compiled/) · [airline_compiled/](airline_compiled/) · [retail_compiled/](retail_compiled/) |
| SOPBench | Bank、DMV、Healthcare、Hotel、Library、Online Market、University 各一份 | [sopbench_compiled/](sopbench_compiled/) 内七个同名 JSON |
| ToolSandbox | 一份手机助手 schema，含专用任务族和通用可见工具流程 | [toolsandbox_compiled/](toolsandbox_compiled/) |

共 11 份领域 schema。一次 repair 或一次工具调用都使用当前领域的同一份定义。历史目录 `airline/`、`retail/`、`telecom_solo/`、`telecom_corrected/` 与 `toolsandbox/` 保留早期版本，`alfworld/` 用于历史文字游戏实验。主实验的选择逻辑见[运行入口](../../scripts/run.py)，重建步骤见[生成器说明](../schemagen/README.md)。
