# 代码目录

从 **[schemaflex/](schemaflex/)** 开始阅读我们的方法。官方评测源码在上一级的 [benchmark/](../benchmark/)，没有混入这里的实现。

| 目录 | 内容 |
|---|---|
| [schemaflex/](schemaflex/) | 工作记忆、依赖判断、子任务选择、工具执行和状态更新 |
| [schemas/](schemas/) | 各领域的任务与子任务定义。以 [Telecom 任务](schemas/telecom_compiled/task_spec.json) 和 [子任务](schemas/telecom_compiled/subtask_spec.json) 为例 |
| [schemagen/](schemagen/) | 从资料生成 schema 的离线代码。常规评测直接读取已保存的定义 |
| [baselines/](baselines/) | 各评测使用的对照方法 |
| [adapters/](adapters/) | 各环境的 bridge.py 负责创建任务、接入代理并调用官方评分器 |

运行实验请从仓库根目录使用 [scripts/run.sh](../scripts/run.sh)。脚本会选择对应的 Python 环境和模块路径。
