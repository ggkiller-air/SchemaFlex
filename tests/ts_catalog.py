"""Exercise routing on every official scenario without invoking tools or a model."""

from collections import Counter
from tool_sandbox.common.execution_context import set_current_context
from bridge import collection, RAPID, ROOT
from schemaflex.toolsandbox.schema_single_agent import MySLMAgent
import json

pool = collection()
assert set(pool) == set(
    json.loads((ROOT / "configs/tasksets/toolsandbox-full.json").read_text())
)
local_ids = json.loads((ROOT / "configs/tasksets/toolsandbox-no-rapidapi.json").read_text())
assert len(local_ids) == 515
assert set(local_ids) == {
    name for name, scenario in pool.items()
    if RAPID.isdisjoint(scenario.starting_context.get_available_tools(scrambling_allowed=False))
}
agent = MySLMAgent(model_name="test", base_url="http://127.0.0.1:1/v1")
counter = Counter()
for name, scenario in pool.items():
    set_current_context(scenario.starting_context)
    agent.scenario_name = name
    agent.use_generic = name.endswith("_tool_name_scrambled") or not any(
        name.startswith(k) for k in agent.task_spec
    )
    family = agent._family()
    counter["generic" if agent.use_generic else "paper_family"] += 1
    for st in family["base_subtask_sequence"]:
        assert (
            st["subtask_type"] == "RESPOND" or st["subtask_type"] in agent.subtask_spec
        ), (name, st)
    assert callable(scenario.evaluation.evaluate)
print("ToolSandbox routing", counter)
