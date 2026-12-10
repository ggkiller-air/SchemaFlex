# SchemaFlex 方法实现

先看 [Telecom 对话代理](tau2/corrected/schema_user_agent.py) 的 `SchemaUserAgent.generate_next_message()`。base 每轮调用这个方法。再对照 [基础类](tau2/corrected/schema_agent.py) 和 [Telecom 子任务定义](../schemas/telecom_compiled/subtask_spec.json) 阅读状态如何变化。

## 跟一轮对话

1. **初始化工作记忆**。在 [schema_user_agent.py](tau2/corrected/schema_user_agent.py) 找 `get_init_state()`，查看如何建立任务状态。
2. **决定下一步**。在同一文件看 `_active_subtask()`。对照 [task_spec.json](../schemas/telecom_compiled/task_spec.json) 中的任务顺序和子任务的 `when`、`done_when_all` 条件。
3. **选择工具或询问用户**。查看 `_build_executor_messages()` 和主循环。基础类的 `_tool_subset()` 限定当前步骤能用的工具。
4. **写回工作记忆**。用户回答由 `_update_from_user_reply()` 处理。工具回执的处理见 [schema_agent.py](tau2/corrected/schema_agent.py) 的 `_state_update()` 和 `_apply_patch_ops()`，后者检查允许修改的字段。下一步会重新判断依赖。

## 按实验找实现

| 实验 | 代码入口 |
|---|---|
| τ² Airline 和 Retail 对话 | [schema_user_agent.py](tau2/schema_user_agent.py) 的 SchemaUserAgent |
| τ² Telecom Solo | [schema_agent.py](tau2/schema_agent.py) 的 SchemaSoloAgent |
| RQ2 调度消融 | [scheduler_ablation.py](tau2/corrected/scheduler_ablation.py) 的 _priority() 和 [schema_order.py](tau2/corrected/schema_order.py)。Telecom 对话默认选择 base |
| SOPBench 七个领域 | [schemaflex_agent.py](sopbench/schemaflex_agent.py) 的 run_task() 串起意图提取、流程约束判断和工具执行 |
| ToolSandbox | [单轮](toolsandbox/schema_single_agent.py) 和 [多轮](toolsandbox/schema_dialog_agent.py) 的 respond() |
| ALFWorld | [compile_alfworld.py](../schemagen/compile_alfworld.py) 生成 [schema](../schemas/alfworld/)，[适配器](../adapters/alfworld/bridge.py) 将其交给 LightWM 执行。该实验没有单独的 SchemaFlex 对话代理 |

从命令追踪到模型时，先看 [scripts/run.py](../../scripts/run.py) 如何选任务，再看相应环境的 [bridge.py](../adapters/)。例如 [τ² 桥接代码](../adapters/tau2/bridge.py) 注册代理，调用上游 build_orchestrator() 创建对话，保存轨迹后调用 evaluate_simulation() 评分。
